"""
MedScan - standalone prediction script (CPU).

Loads the exported model (models/medscan_model.pt + models/model_config.json),
predicts one chest X-ray and optionally saves a Grad-CAM heat-map.
This file is the starting point of app/services/ai_service.py in the web app.

Usage (from the medscan/ml folder, with the virtual environment active):
    python predict.py path/to/xray.png
    python predict.py path/to/xray.png --gradcam heatmap.png
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image
from torchvision import models

ML_DIR = Path(__file__).resolve().parent
MODEL_DIR = ML_DIR / "models"


# ---------- preprocessing: identical to notebook 01 ----------
def to_gray8(img):
    if img.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        arr = np.asarray(img, dtype=np.float32)
        lo, hi = float(arr.min()), float(arr.max())
        arr = (arr - lo) / max(hi - lo, 1e-6) * 255.0
        return Image.fromarray(arr.astype(np.uint8))
    if img.mode in ("RGBA", "LA", "P", "CMYK"):
        img = img.convert("RGB")
    return img.convert("L")


def preprocess(img, size, mean, std):
    gray = to_gray8(img).resize((size, size), Image.BICUBIC)
    arr = np.asarray(gray.convert("RGB"), dtype=np.float32) / 255.0          # H x W x 3
    arr = (arr - np.array(mean, dtype=np.float32)) / np.array(std, dtype=np.float32)
    return gray, torch.from_numpy(arr.transpose(2, 0, 1)).unsqueeze(0)       # 1 x 3 x H x W


# ---------- model ----------
def build_model(name, num_classes):
    if name == "resnet50":
        m = models.resnet50(weights=None)
        m.fc = nn.Linear(m.fc.in_features, num_classes)
    elif name == "efficientnet_b0":
        m = models.efficientnet_b0(weights=None)
        m.classifier[1] = nn.Linear(m.classifier[1].in_features, num_classes)
    elif name == "convnext_tiny":
        m = models.convnext_tiny(weights=None)
        m.classifier[2] = nn.Linear(m.classifier[2].in_features, num_classes)
    else:
        raise ValueError(f"unknown model {name}")
    return m


def gradcam_layer(model, name):
    return model.layer4[-1] if name == "resnet50" else model.features[-1]   # EfficientNet-B0 / ConvNeXt-Tiny


class XrayClassifier:
    """Load once, then call .predict() for every uploaded image."""

    def __init__(self, model_dir=MODEL_DIR):
        model_dir = Path(model_dir)
        self.config = json.loads((model_dir / "model_config.json").read_text())
        self.classes = self.config["classes"]
        self.name = self.config["model_name"]
        self.model = build_model(self.name, len(self.classes))
        state = torch.load(model_dir / "medscan_model.pt", map_location="cpu", weights_only=True)
        self.model.load_state_dict(state)
        self.model.eval()
        self._acts = self._grads = None
        gradcam_layer(self.model, self.name).register_forward_hook(self._hook)

    def _hook(self, module, inputs, output):
        self._acts = output
        if output.requires_grad:
            output.register_hook(lambda g: setattr(self, "_grads", g))

    def predict(self, image_path, with_gradcam=False):
        t0 = time.perf_counter()
        with Image.open(image_path) as img:
            gray, x = preprocess(img, self.config["img_size"], self.config["mean"], self.config["std"])
        if with_gradcam:
            with torch.enable_grad():
                logits = self.model(x)
                idx = int(logits.argmax(1))
                self.model.zero_grad(set_to_none=True)
                logits[0, idx].backward()
            weights = self._grads.mean(dim=(2, 3), keepdim=True)
            cam = F.relu((weights * self._acts).sum(1, keepdim=True))
            cam = F.interpolate(cam, size=x.shape[-2:], mode="bilinear", align_corners=False)[0, 0]
            cam = (cam - cam.min()) / (cam.max() - cam.min() + 1e-8)
            cam = cam.detach().numpy()
            # keep nothing of this image: the hooks' tensors and the parameter gradients of the backward pass
            # (about as large as the model) are not needed again, and the web app keeps the model for days
            self._acts = self._grads = None
            self.model.zero_grad(set_to_none=True)
        else:
            with torch.inference_mode():
                logits = self.model(x)
            cam = None
        probs = F.softmax(logits.detach(), 1)[0].numpy()
        idx = int(probs.argmax())
        return {
            "predicted_class": self.classes[idx],
            "confidence": float(probs[idx]),
            "probabilities": {c: float(p) for c, p in zip(self.classes, probs)},
            "model_name": self.config["architecture"],
            "inference_ms": round((time.perf_counter() - t0) * 1000, 1),
            "gradcam": cam,          # numpy array H x W in [0,1] (or None)
            "image_224": gray,       # PIL grayscale image the model saw
        }


def jet(v):
    r = np.clip(1.5 - np.abs(4 * v - 3), 0, 1)
    g = np.clip(1.5 - np.abs(4 * v - 2), 0, 1)
    b = np.clip(1.5 - np.abs(4 * v - 1), 0, 1)
    return np.stack([r, g, b], -1)


def heatmap_image(cam):
    """The Grad-CAM map as an opaque colour picture (dark blue = no influence ... dark red = most influence), the
    size of the model input. The web app stores it and lays it over the X-ray with an opacity the doctor chooses
    (US-17); at the default opacity of 0.45 it looks like the overlays of notebook 03 (save_overlay below)."""
    colours = jet(np.asarray(cam, dtype=np.float32))
    return Image.fromarray(np.rint(colours * 255).astype(np.uint8))


def save_overlay(gray_img, cam, out_path, alpha=0.45):
    base = np.asarray(gray_img, dtype=np.float32)[..., None].repeat(3, -1) / 255.0
    out = np.clip((1 - alpha) * base + alpha * jet(cam), 0, 1)
    Image.fromarray((out * 255).astype(np.uint8)).save(out_path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="MedScan chest X-ray pre-screening (decision support only)")
    ap.add_argument("image", help="path to a chest X-ray image (png/jpg)")
    ap.add_argument("--gradcam", help="save a Grad-CAM overlay to this file")
    args = ap.parse_args()

    clf = XrayClassifier()
    res = clf.predict(args.image, with_gradcam=bool(args.gradcam))
    print(f"\nAI suggestion : {res['predicted_class']}  ({res['confidence']:.1%})")
    for c, p in sorted(res["probabilities"].items(), key=lambda kv: -kv[1]):
        print(f"  {c:20s} {p:6.1%}  {'#' * int(p * 30)}")
    print(f"Model: {res['model_name']} | time: {res['inference_ms']} ms on CPU")
    if args.gradcam:
        save_overlay(res["image_224"], res["gradcam"], args.gradcam)
        print("Grad-CAM saved to", args.gradcam)
    print("\nNOTE: decision support only - the result must be confirmed by a doctor.")
