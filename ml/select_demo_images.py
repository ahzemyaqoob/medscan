"""
MedScan - pick the fixed set of demo / test X-rays (thesis test data plan, D33).

Reads the Phase 1 predictions of the deployed model on the held-out TEST split
(results/tables/test_predictions_convnext_tiny.csv) and copies a small, documented set of images
that covers every path of the web e-service:

  2 x COVID-19, 2 x Bacterial, 2 x Viral Pneumonia, correct, confidence >= 0.70  -> urgency High
  2 x Emphysema                                                                  -> Medium
  2 x Normal, correct, confidence >= 0.70                                        -> Low
  2 x confidence < 0.70 (uncertain)                                              -> Medium
  2 x misclassified (a pneumonia predicted as Normal, if any)                    -> doctor corrects it
  + 2 invalid files: a text file renamed to .png, and an image larger than 10 MB  -> upload refused

The images are copied to ml/data/demo_images/ (ignored by Git: dataset images are never uploaded).
demo_images.csv lists for each file the true class, the model's answer from Colab and the urgency
MedScan must show - so every check in docs/PHASE4_GUIDE.md has an expected result.

Image source (first one found):
  --dataset <folder>   the ORIGINAL Kaggle images (Dataset_5_Class_Original) - preferred (full resolution)
  data/images_224/  or  data/images_224.zip   (the preprocessed 224x224 test images from Phase 1)

Usage (from the medscan folder, virtual environment active):
    python -m ml.select_demo_images
    python -m ml.select_demo_images --dataset "D:\\Datasets\\Dataset_5_Class_Original"
"""
import argparse
import csv
import io
import os
import shutil
import sys
import zipfile
from pathlib import Path

ML_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ML_DIR.parent))                       # to use the web app's urgency rule
from app.services.case_service import urgency_for          # noqa: E402  (Table 3.4, one single rule)
from config import Config                                    # noqa: E402

ACUTE = ("COVID-19", "Bacterial Pneumonia", "Viral Pneumonia")
SLUG = {"COVID-19": "covid", "Bacterial Pneumonia": "bacterial", "Viral Pneumonia": "viral",
        "Emphysema": "emphysema", "Normal": "normal"}


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def pick(rows, n):
    """n rows: the most confident one and, for variety, ones from the middle of the list."""
    rows = sorted(rows, key=lambda r: -float(r["confidence"]))
    if len(rows) <= n:
        return rows
    chosen = [rows[0]] + [rows[len(rows) * k // n] for k in range(1, n)]
    return chosen[:n]


def find_original(dataset, orig_path):
    """orig_path was stored relative to the download folder; accept the folder at any level."""
    parts = Path(orig_path.replace("\\", "/")).parts
    for start in range(len(parts)):
        candidate = Path(dataset, *parts[start:])
        if candidate.is_file():
            return candidate
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--dataset", help="folder of the original Kaggle images (optional)")
    ap.add_argument("--out", default=str(ML_DIR / "data" / "demo_images"))
    args = ap.parse_args()

    pred_csv = ML_DIR / "results" / "tables" / "test_predictions_convnext_tiny.csv"
    if not pred_csv.is_file():
        raise SystemExit(f"Missing {pred_csv}. Copy the Phase 1 results folder from Google Drive first.")
    preds = read_csv(pred_csv)
    origin = {r["rel_path"]: r.get("orig_path", "") for r in read_csv(ML_DIR / "data" / "test.csv")} \
        if (ML_DIR / "data" / "test.csv").is_file() else {}

    def ok(r):  return r["true"] == r["pred"]
    def conf(r): return float(r["confidence"])
    groups = []
    for cls in ACUTE:
        groups.append((f"high_{SLUG[cls]}", pick([r for r in preds if ok(r) and r["true"] == cls and conf(r) >= 0.70], 2)))
    groups.append(("medium_emphysema", pick([r for r in preds if ok(r) and r["true"] == "Emphysema"], 2)))
    groups.append(("low_normal", pick([r for r in preds if ok(r) and r["true"] == "Normal" and conf(r) >= 0.70], 2)))
    unsure = [r for r in preds if conf(r) < 0.70]
    unsure_normal = [r for r in unsure if r["pred"] == "Normal"]
    unsure_other = [r for r in unsure if r["pred"] in ACUTE]
    groups.append(("medium_uncertain", pick(unsure_normal, 1) + pick(unsure_other, 1) if unsure_normal and unsure_other else pick(unsure, 2)))
    missed = [r for r in preds if r["true"] in ACUTE and r["pred"] == "Normal"]
    groups.append(("misclassified", pick(missed or [r for r in preds if not ok(r)], 2)))

    # image source
    folder224, zip224 = ML_DIR / "data" / "images_224", ML_DIR / "data" / "images_224.zip"
    z = zipfile.ZipFile(zip224) if zip224.is_file() else None
    znames = {n.lstrip("./"): n for n in z.namelist()} if z else {}

    def source(r):
        if args.dataset and origin.get(r["rel_path"]):
            found = find_original(args.dataset, origin[r["rel_path"]])
            if found:
                return found.read_bytes(), found.suffix.lower(), "original"
        if (folder224 / r["rel_path"]).is_file():
            return (folder224 / r["rel_path"]).read_bytes(), ".png", "images_224"
        if r["rel_path"] in znames:
            return z.read(znames[r["rel_path"]]), ".png", "images_224.zip"
        raise SystemExit(f"Image {r['rel_path']} not found. Give --dataset, or put images_224.zip into ml/data/.")

    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    rows, n = [], 0
    threshold = Config.URGENCY_THRESHOLD
    for group, chosen in groups:
        for r in chosen:
            n += 1
            data, ext, src = source(r)
            urgency, reason = urgency_for(r["pred"], conf(r), threshold)
            suffix = f"_really_{SLUG[r['true']]}" if group == "misclassified" else ""
            name = f"{n:02d}_{group}{suffix}{ext if ext in ('.png', '.jpg', '.jpeg') else '.png'}"
            (out / name).write_bytes(data)
            rows.append({"file": name, "group": group, "true_class": r["true"], "ai_prediction": r["pred"],
                         "confidence": f"{conf(r):.4f}", "expected_urgency": urgency.capitalize(),
                         "expected_reason": reason, "source": src, "rel_path": r["rel_path"]})

    # two invalid files (upload must be refused, US-04)
    (out / "90_invalid_text_renamed.png").write_text("This is a text file, not an image.\n")
    big = out / "91_invalid_larger_than_10MB.png"
    from PIL import Image
    Image.frombytes("RGB", (2400, 2400), os.urandom(2400 * 2400 * 3)).save(big)   # noise does not compress
    for f, why in ((out / "90_invalid_text_renamed.png", "refused: not a real PNG/JPEG"),
                   (big, f"refused: {big.stat().st_size / 1e6:.1f} MB > 10 MB")):
        rows.append({"file": f.name, "group": "invalid", "true_class": "", "ai_prediction": "", "confidence": "",
                     "expected_urgency": "", "expected_reason": why, "source": "generated", "rel_path": ""})

    with open(out / "demo_images.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)

    print(f"{n} X-rays + 2 invalid files copied to {out}\n")
    print(f"{'file':42s} {'true class':20s} {'AI (Colab)':20s} {'conf':>6s}  expected")
    for r in rows:
        print(f"{r['file']:42s} {r['true_class']:20s} {r['ai_prediction']:20s} {r['confidence'][:5]:>6s}  "
              f"{r['expected_urgency'] + ' - ' if r['expected_urgency'] else ''}{r['expected_reason']}")
    print("\nThe list is also in demo_images.csv. These images stay on your computer (ml/data is ignored by Git).")


if __name__ == "__main__":
    main()
