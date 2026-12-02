"""
ai_service: the AI pre-screening (UC06, thesis Section 4.1, Table 4.1).

* The trained ConvNeXt-Tiny from Phase 1 is used through `XrayClassifier` in ml/predict.py, so the web
  app applies exactly the preprocessing that the model was trained and evaluated with.
* The model is loaded ONCE per running application, by one background worker thread. The same worker
  runs every prediction, one after another (the model object is not shared between threads). The first
  request to the application starts the loading, so the model is usually ready before the first upload;
  commands such as `flask db upgrade` never load PyTorch.
* Before loading, the SHA-256 of the model file is compared with MODEL_SHA256 from .env (SC-16, D63).
  The file is loaded with torch.load(weights_only=True), which refuses to run code stored in the file.
  The first 12 hex characters of the hash are stored with every prediction as `model_version`.
* Any problem (switched off, file missing, hash wrong, PyTorch missing, error or time-out during the
  prediction) raises AIUnavailable. The caller then moves the case to *AI Failed* (T3) and it still
  reaches a doctor (US-22, NFR-15).

* Every prediction also returns the Grad-CAM heat-map as a PNG picture (`heatmap_png`, plan step 5.1, US-17).
  The heat-map is optional (UC06 alternative flow 2a): if only the heat-map cannot be made, the prediction
  is returned without it, and the case is still screened normally.

The AI only *suggests*: its result is shown to doctors, never to patients (D20).
"""
import hashlib
import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from flask import current_app

from ..models import CLASSES

EXTENSION_KEY = "medscan_ai"


class AIUnavailable(Exception):
    """The AI could not give a result for this case. The message is technical, never medical."""


def sha256_of(path, chunk=1024 * 1024):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


class AIService:
    """One instance per Flask application (app.extensions["medscan_ai"])."""

    def __init__(self, app):
        self.model_dir = app.config["MODEL_DIR"]
        self.expected_sha256 = app.config["MODEL_SHA256"]
        self.enabled = app.config["AI_ENABLED"]
        self.timeout = app.config["AI_TIMEOUT_SECONDS"]
        self.logger = app.logger
        self.classifier = None          # XrayClassifier once loaded
        self.model_name = None          # e.g. "ConvNeXt-Tiny"
        self.model_version = None       # first 12 hex characters of the file's SHA-256
        self.error = None               # why the AI is not available (technical text)
        self.load_seconds = None
        self._loaded = False
        self._warm_started = False
        self._predictor = None          # tests: a function path -> result dict (no PyTorch needed)
        self._executor = None
        self._start_lock = threading.Lock()

    # ------------------------------------------------------------------ loading
    def _executor_(self):
        with self._start_lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="medscan-ai")
            return self._executor

    def warm_up(self):
        """Start loading in the background (called by the first request); returns at once."""
        if self._warm_started or not self.enabled or self._predictor is not None:
            return
        with self._start_lock:
            if self._warm_started:
                return
            self._warm_started = True
        self._executor_().submit(self._load)

    def _load(self):
        """Runs in the worker thread. Sets either self.classifier or self.error; never raises."""
        if self._loaded:
            return
        self._loaded = True
        t0 = time.perf_counter()
        try:
            weights = self.model_dir / "medscan_model.pt"
            config_file = self.model_dir / "model_config.json"
            if not weights.is_file() or not config_file.is_file():
                raise AIUnavailable(f"model files not found in {self.model_dir}")
            config = json.loads(config_file.read_text(encoding="utf-8"))
            if tuple(config.get("classes", ())) != CLASSES:              # the database accepts only these
                raise AIUnavailable("model classes do not match the five MedScan classes")
            if not self.expected_sha256:
                raise AIUnavailable("MODEL_SHA256 is not set in .env (run `flask model-info`)")
            actual = sha256_of(weights)
            if actual != self.expected_sha256:
                raise AIUnavailable("model file SHA-256 does not match MODEL_SHA256 (file changed?)")
            try:
                from ml.predict import XrayClassifier        # imports PyTorch: only now, only once
            except ImportError as e:
                raise AIUnavailable(f"PyTorch is not installed ({e.name})")
            self.classifier = XrayClassifier(self.model_dir)
            self.model_name = config.get("architecture", config.get("model_name", "unknown"))
            self.model_version = actual[:12]
            self.load_seconds = round(time.perf_counter() - t0, 2)
            self.logger.info("AI model loaded: %s, version %s, in %.1f s",
                             self.model_name, self.model_version, self.load_seconds)
        except AIUnavailable as e:
            self.error = str(e)
            self.logger.warning("AI pre-screening switched off: %s. New cases go to 'AI Failed' "
                                "and are reviewed without AI (T3).", self.error)
        except Exception as e:                                   # broken file, wrong format, ...
            self.error = f"model could not be loaded ({type(e).__name__})"
            self.logger.exception("AI model could not be loaded")

    # ------------------------------------------------------------------ prediction
    def _run(self, image_path):
        """Runs in the worker thread."""
        self._load()
        if self.classifier is None:
            raise AIUnavailable(self.error or "AI not loaded")
        try:
            result = self.classifier.predict(image_path, with_gradcam=True)
            result["heatmap_png"] = self._heatmap_png(result["gradcam"])
        except Exception:
            # UC06 2a: a problem with the heat-map alone must not cost the prediction. Predict again without
            # it; if the prediction itself is the problem, this raises too and the case takes the T3 path.
            self.logger.warning("Grad-CAM heat-map could not be made; predicting without it", exc_info=True)
            result = self.classifier.predict(image_path)
            result["heatmap_png"] = None
        result.pop("gradcam", None)                                 # the numpy map and the 224 x 224 picture are
        result.pop("image_224", None)                               # not needed after this point
        return result

    @staticmethod
    def _heatmap_png(cam):
        from ml.predict import heatmap_image                        # PyTorch is loaded by now
        buffer = io.BytesIO()
        heatmap_image(cam).save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()

    def predict(self, image_path):
        """Result dict of XrayClassifier.predict plus model_name/model_version, or AIUnavailable."""
        if self._predictor is not None:                          # tests
            result = dict(self._predictor(image_path))
            result.setdefault("model_name", "Test model")
            result.setdefault("model_version", "test00000000")
            result.setdefault("inference_ms", 1.0)
            return result
        if not self.enabled:
            raise AIUnavailable("AI pre-screening is switched off (AI_ENABLED=0)")
        future = self._executor_().submit(self._run, image_path)
        try:
            result = future.result(timeout=self.timeout)
        except FutureTimeout:
            raise AIUnavailable(f"no result within {self.timeout} s")
        except AIUnavailable:
            raise
        except Exception as e:                                   # error inside the model for this image
            self.logger.exception("AI prediction failed")
            raise AIUnavailable(f"prediction failed ({type(e).__name__})")
        result["model_name"] = self.model_name
        result["model_version"] = self.model_version
        return result

    def status(self):
        """For the administrator's technical page: is the AI ready? (No medical content.)"""
        if self._predictor is not None:
            return {"ready": True, "text": "Test model"}
        if not self.enabled:
            return {"ready": False, "text": "Switched off (AI_ENABLED=0)"}
        if self.classifier is not None:
            return {"ready": True, "text": f"{self.model_name}, version {self.model_version}"}
        if self.error:
            return {"ready": False, "text": self.error}
        return {"ready": False, "text": "Loading…"}

    def use_predictor(self, function):
        """Tests: replace the model by a plain function (path -> dict)."""
        self._predictor = function


def init_app(app):
    service = AIService(app)
    app.extensions[EXTENSION_KEY] = service
    if not app.testing:
        app.before_request(service.warm_up)                      # first request starts loading the model


def ai():
    return current_app.extensions[EXTENSION_KEY]
