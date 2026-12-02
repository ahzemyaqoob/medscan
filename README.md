# MedScan

**A web-based e-service for AI-assisted chest X-ray pre-screening and doctor review**

Bachelor thesis project, Vilnius University Šiauliai Academy (Institute of Regional Development), Software Engineering, 2026.
Author: Ahzem Yaqoob · Supervisor: Lect. Irina Liušicyna

> ⚠️ **Research prototype, not a medical device.** MedScan is not certified under the EU Medical Device Regulation (2017/745) and must not be used for real diagnosis. The AI output is decision support only; every result is confirmed by a doctor. Only public, anonymised images are used, and no real patient data is in this repository.

---

## Contents

1. [What MedScan does](#1-what-medscan-does)
2. [How it is built](#2-how-it-is-built)
3. [The AI model and its results](#3-the-ai-model-and-its-results)
4. [Repository structure](#4-repository-structure)
5. [Quick start (Windows)](#5-quick-start-windows)
6. [The model file](#6-the-model-file)
7. [Checks built into the application](#7-checks-built-into-the-application)
8. [Reproducing the AI results](#8-reproducing-the-ai-results)
9. [Security and privacy](#9-security-and-privacy)
10. [Limitations](#10-limitations)
11. [Licence, data and acknowledgements](#11-licence-data-and-acknowledgements)

---

## 1. What MedScan does

Small clinics often wait a long time between taking a chest X-ray and receiving a radiologist's report. MedScan supports this workflow as an e-service with three roles:

| Role | What the person can do |
|---|---|
| **Patient** | Register, upload a chest X-ray with consent, follow the status of the case, cancel a case that is still waiting, see the final result, download a PDF report, delete the account |
| **Doctor** | Work through a review queue sorted by urgency, view the X-ray with the AI suggestion and a Grad-CAM heat-map, confirm or correct the diagnosis with notes, release a case |
| **Administrator** | Approve or reject doctor registrations, activate or deactivate accounts, release stuck cases, read the audit log and the statistics (no access to X-rays or diagnoses) |

**The workflow**

1. The patient uploads a chest X-ray. The file is validated by its content (PNG or JPEG, at most 10 MB) and stored under a random name outside the public folder.
2. An AI model (ConvNeXt-Tiny) pre-screens the image at once on the processor. It suggests one of five classes (Normal, COVID-19, Bacterial Pneumonia, Viral Pneumonia, Emphysema) with a confidence value and a **Grad-CAM heat-map** that shows where the model looked.
3. The case gets an **urgency** (high, medium, low) from the class and the confidence, so urgent cases come first in the doctor's queue. A high urgency also e-mails the doctors. If the AI fails, the case is still reviewable (urgency medium).
4. A doctor starts the review (only one doctor can hold a case), compares the X-ray with the AI suggestion, chooses the final class and adds notes.
5. The patient is told by e-mail (without medical content) that the result is ready, and sees the doctor-approved result and the PDF report. The AI result is hidden from the patient while the case waits.

The AI never decides. It prioritises and speeds up the doctor's work (*human in the loop*).

## 2. How it is built

| Layer | Technology |
|---|---|
| Web back end | Python 3.11, Flask (application factory, blueprints per role), Flask-Login, Flask-WTF (CSRF), Flask-SQLAlchemy with SQLite, Flask-Migrate, Flask-Mail |
| Web front end | server-rendered HTML (Jinja2), Bootstrap 5, Chart.js (statistics), the Atkinson Hyperlegible font |
| AI | PyTorch, torchvision (ConvNeXt-Tiny), own Grad-CAM implementation, CPU inference with a time limit |
| Reports and e-mail | ReportLab (PDF), SMTP (e-mail printed in the terminal if no server is configured) |
| Tests | pytest |

The code has strict layers: **routes** (`app/patient`, `app/doctor`, `app/admin`, `app/auth`) call **services** (`app/services`: cases, accounts, AI, reports, notifications, audit), and only the services use the **data layer** (`app/models.py`). The services are the only place where business rules live; for example, `case_service` is the only code that changes the status of a case.

```
Browser ──► Flask routes (auth · patient · doctor · admin)
                 │  call
                 ▼
            Services: case · account · AI · report · notification · audit · security
                 │                     │
                 ▼                     ▼
            Data layer (SQLAlchemy,    AI module (ml/predict.py: ConvNeXt-Tiny + Grad-CAM,
            SQLite)                    one worker thread, 30 s time limit)
```

**States of a case:** Submitted → AI Screened (or AI Failed) → Under Review → Completed (or Cancelled).

## 3. The AI model and its results

Three ImageNet-pretrained networks were fine-tuned on the same data with identical settings and compared once on a held-out test set of 1,654 images. **ConvNeXt-Tiny** was selected and is the model used by the web application.

| Model | Accuracy | Macro F1 [95 % CI] | Macro AUC | ECE | CPU time per image* | File size |
|---|---|---|---|---|---|---|
| ResNet-50 | 0.862 | 0.857 [0.841, 0.872] | 0.976 | 0.045 | 123 ms | 94 MB |
| EfficientNet-B0 | 0.863 | 0.854 [0.839, 0.871] | 0.976 | 0.051 | 38 ms | 16 MB |
| **ConvNeXt-Tiny** (selected) | **0.877** | **0.868** [0.852, 0.884] | **0.979** | **0.042** | 121 ms | 111 MB |

\*2-core CPU, batch size 1 (see `ml/results/figures/fig13_model_comparison.png`).

- **Selection rule (fixed before testing):** highest macro F1; models within 0.01 of the best count as tied, and the fastest of those wins. The differences between the models are small and not statistically significant after Bonferroni correction (McNemar tests).
- **Per class (ConvNeXt-Tiny, F1):** COVID-19 0.97 · Emphysema 0.99 · Normal 0.97 · Bacterial Pneumonia 0.78 · Viral Pneumonia 0.64. Most errors are confusions between bacterial and viral pneumonia.
- **Confidence:** predictions with a confidence of at least 0.70 are 91 % correct, those below only 53 %. This is the basis of the urgency rule.

**Model card**

| | |
|---|---|
| Architecture | ConvNeXt-Tiny (Liu et al., 2022), ImageNet-pretrained, all layers fine-tuned, last layer replaced by 5 outputs |
| Classes (output order) | Bacterial Pneumonia, COVID-19, Emphysema, Normal, Viral Pneumonia |
| Input | chest X-ray → 8-bit grayscale → 224 × 224 (bicubic) → 3 channels → ImageNet normalisation (identical in training and in the web application) |
| Training | cross-entropy with class weights, AdamW (learning rate 1e-4), ReduceLROnPlateau, early stopping, augmentation without flips, mixed precision, seed 42, Google Colab T4 GPU |
| Data | 8,334 training / 1,736 validation / 1,654 test images from the Kaggle dataset described in [`ml/data/README.md`](ml/data/README.md), own duplicate-aware split |
| Explainability | Grad-CAM on the last feature block |
| Intended use | research prototype; decision support inside MedScan, always confirmed by a doctor |
| Not intended for | clinical diagnosis, use without a doctor, X-ray devices or patient groups not present in the training data |

The results are in `ml/results/` (17 figures as PNG, tables as CSV, `results_summary.md`). Grad-CAM shows that for some classes the model partly relies on image borders or the neck region (see [Limitations](#10-limitations)).

<p align="center">
  <img src="ml/results/figures/fig13_model_comparison.png" width="95%" alt="Comparison of the three models"><br>
  <img src="ml/results/figures/fig09_confusion_matrix_convnext_tiny.png" width="75%" alt="Confusion matrix of ConvNeXt-Tiny"><br>
  <img src="ml/results/figures/fig15_gradcam_examples_convnext_tiny.png" width="75%" alt="Grad-CAM examples">
</p>

## 4. Repository structure

```
medscan/
├── README.md                  this file
├── config.py                  settings of the web application (reads secrets from the environment)
├── requirements.txt           exact package versions of the web application
├── install_check.py           checks a new computer; `--make-env` creates .env (standard library only)
├── .env.example               template for .env (never put real secrets here)
├── .flaskenv                  settings for the `flask` command (no secrets)
├── demo_accounts.csv          fictional demo accounts for `flask seed-demo`
├── app/                       Flask application: models, services, blueprints, templates, static files
├── migrations/                database migrations (`flask db upgrade`)
└── ml/                        AI module
    ├── notebooks/             01 data preparation · 02 training · 03 evaluation, Grad-CAM and export
    ├── predict.py             prediction and Grad-CAM for one image (also used by the web application)
    ├── select_demo_images.py  picks the fixed set of demo X-rays from your own copy of the dataset
    ├── requirements.txt       packages for the notebooks (only needed to retrain)
    ├── data/                  split lists and dataset facts; the images are NOT included (see ml/data/README.md)
    ├── models/                deployed model medscan_model.pt (Git LFS) and model_config.json
    └── results/               figures, tables and results_summary.md
```

## 5. Quick start (Windows)

Needs **Windows 10/11**, **Python 3.11**, about 3 GB of disk space and internet access for the installation (the pages load Bootstrap and Chart.js from a CDN). No GPU is needed. Use a plain folder such as `C:\medscan` (not OneDrive). If you clone the repository, install [Git LFS](https://git-lfs.com/) first (see [section 6](#6-the-model-file)).

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # this window only
py -3.11 -m venv venv
venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt          # 5-15 minutes (includes the CPU build of PyTorch)
python install_check.py --make-env       # creates .env with a new secret key and the model checksum, then checks everything
flask db upgrade                         # creates instance/medscan.db
flask seed-demo                          # demo accounts (+ sample cases, see below); asks y/N
flask run                                # open http://127.0.0.1:5000
```

`install_check.py` prints `[ OK ]`, `[WARN]` or `[FAIL]` for each check together with the command that fixes it. It never prints a secret and never overwrites an existing `.env`.

**Demo accounts.** `flask seed-demo` creates the fictional accounts of `demo_accounts.csv` (one administrator, patients and doctors in different states; the e-mail addresses end in `@medscan-test.lt` and the passwords are throw-away demo passwords). They are meant for a local demonstration only. The sample cases (14 cases covering every path of the workflow) need sample X-rays in `ml/data/demo_images/`. These are images from the dataset and are not distributed with the repository: after downloading the dataset (see [`ml/data/README.md`](ml/data/README.md)) run `python -m ml.select_demo_images --dataset "<path to Dataset_5_Class_Original>"`. Without them, use `flask seed-demo --no-cases` and upload your own X-rays.

**First administrator on a real installation:** `flask create-admin` (this is never possible on the website).

**E-mail (optional).** Without settings, every e-mail is printed in the terminal that runs `flask run`. To send real test e-mails, enter the SMTP server of a test inbox (for example [Mailtrap](https://mailtrap.io)) in `.env`; the available settings are listed in `.env.example`. Check with `flask mail-check --to someone@medscan-test.lt`.

**Useful commands**

| Command | Purpose |
|---|---|
| `flask model-info` | checks the model file and prints the `MODEL_SHA256` line for `.env` |
| `flask demo-check` | is the sample clinic ready to show? (reads only) |
| `flask security-check` | reports the state of the security controls of this installation (reads only) |
| `flask list-users` | lists accounts with role and state (never passwords) |
| `flask set-password`, `flask unlock-login` | emergency help from the server |
| `flask ai-retry` | pre-screens cases that were left unscreened |
| `python ml\predict.py <image.png> --gradcam heatmap.png` | prediction and Grad-CAM for one image on the command line |

## 6. The model file

The trained model `ml/models/medscan_model.pt` (about 111 MB) is larger than GitHub's limit of 100 MB per file, so it is stored with **[Git LFS](https://git-lfs.com/)**.

```bash
git lfs install                 # once per computer
git clone <repository-url>      # the model is downloaded with the clone
# in an existing clone:
git lfs pull
```

Check: the file must be about 111 MB. If it is only about 130 bytes, it is still an LFS pointer, so run `git lfs pull`. Without a matching model file the web application still runs, but the AI stays off and every new case is marked "AI not available" (a doctor reviews it anyway). The application accepts the model only if its SHA-256 checksum equals `MODEL_SHA256` in `.env` (`python install_check.py --make-env` or `flask model-info` produce the value).

The checkpoints of all three trained models (`resnet50_best.pt`, `efficientnet_b0_best.pt`, `convnext_tiny_best.pt`) are too large for the repository and are stored on Google Drive: [download folder](https://drive.google.com/drive/folders/1xcRqH4OCPsJRL2boSajSeSSeFPESgIBp?usp=sharing). Put them in `ml/all_trained_models/` to re-run notebook 03 or to compare the models without retraining. A checkpoint is a Python dictionary (`model_state`, `model_name`, `classes`, preprocessing settings, training state); load only files you trust.

Use the model without the web application:

```python
from ml.predict import XrayClassifier

clf = XrayClassifier()                          # loads ml/models/medscan_model.pt once
res = clf.predict("xray.png", with_gradcam=True)
print(res["predicted_class"], res["confidence"])   # res["probabilities"] holds all five classes
```

## 7. Checks built into the application

The application can check itself; all of these commands only read and never change data.

| Command | What it checks |
|---|---|
| `python install_check.py` | the installation: Python version, packages, `.env`, model file and checksum, database, folders |
| `flask model-info` | the model file, its checksum and a test prediction (`--test-image <file>`) |
| `flask security-check` | the state of the security controls of this installation (secret key, cookie settings, headers, pinned packages, model checksum, ...) |
| `flask demo-check` | whether the demo clinic is ready to show (accounts, cases, model, e-mail) |

## 8. Reproducing the AI results

Everything was trained in **Google Colab** (free T4 GPU). The three notebooks in `ml/notebooks/` run in order and save their results to Google Drive (`MyDrive/MedScan/ml/`).

| Notebook | Purpose | GPU | Time |
|---|---|---|---|
| `01_data_preparation` | download the dataset with a Kaggle API token, explore, remove duplicates, preprocess to 224 × 224, stratified duplicate-aware split | no | about 10 min |
| `02_model_training` | fine-tune ResNet-50, EfficientNet-B0 and ConvNeXt-Tiny | yes | about 35 min |
| `03_evaluation_gradcam_export` | test metrics, significance tests, CPU timing, model selection, Grad-CAM, export of the model | recommended | about 10 min |

1. On kaggle.com create an API token (profile → Settings → API).
2. Open [Google Colab](https://colab.research.google.com), upload notebook 01, and add the token as a Colab *Secret* named `KAGGLE_API_TOKEN` (turn on *Notebook access*). The token stays in Colab; it is never stored in this repository.
3. Run notebook 01 (*Runtime → Run all*), then 02 (choose the T4 GPU; after a disconnect run it again, it resumes from the last finished epoch), then 03.
4. Download `medscan_ml_results.zip` from Drive and unpack it into `ml/`.

The random seed is 42 and the exact split is stored in `ml/data/train.csv`, `val.csv` and `test.csv`, so the same images end up in the same split. The notebooks also run locally if you have an NVIDIA GPU (`pip install -r ml/requirements.txt`).

## 9. Security and privacy

- **Secrets stay out of the repository.** `.env` (secret key, optional SMTP credentials) is listed in `.gitignore`; `.env.example` contains only placeholders. The Kaggle token is kept in Colab.
- **Web application:** passwords are stored only as salted scrypt hashes; CSRF protection on every state-changing request; role-based and object-level access checks (a patient sees only their own cases); uploads are validated by content and stored under random names outside the public folder; security headers and a strict content policy; login throttling; a generic message on password-reset and login failures; an audit log of access to medical data (without the content). `flask security-check` reports the state of these controls on your installation.
- **Medical data:** a real installation would process health data (special category under GDPR Article 9). This prototype is for demonstration with public images only; the demo accounts and demo images are fictional or public.

## 10. Limitations

- The dataset merges several public collections. Grad-CAM shows that for some classes (Emphysema, Normal) the model partly uses source-specific cues such as image borders, labels and the neck region (*shortcut learning*). The performance on clinical data is therefore unknown and probably lower.
- Bacterial and viral pneumonia are hard to separate on an X-ray alone (F1 0.78 and 0.64); some acute cases are predicted as Normal, which is why a doctor always reviews the case.
- One train/validation/test split and no external validation set.
- The usability test with people was prepared but not carried out, and some non-functional checks that need other people or other computers were not carried out.
- Not deployed on a server, no REST API, no connection to hospital systems; a research prototype only.

## 11. Licence, data and acknowledgements

- **Code:** no open-source licence has been granted, so all rights are reserved by the author. Please contact the author before reusing the code.
- **Data:** the chest X-ray images are not part of this repository. They belong to their original authors and come from the Kaggle dataset described in [`ml/data/README.md`](ml/data/README.md), which also lists the licence information of the dataset page.
- **Third-party components:** the Atkinson Hyperlegible Next font (SIL Open Font License 1.1, licence text in `app/static/fonts/OFL.txt` and `app/fonts/OFL.txt`); Bootstrap and Chart.js (loaded from a CDN, MIT licence); the Python packages of `requirements.txt` with their own licences.
- **References:** He et al. (2016) *Deep residual learning for image recognition*, CVPR · Tan & Le (2019) *EfficientNet*, ICML · Liu et al. (2022) *A ConvNet for the 2020s*, CVPR · Selvaraju et al. (2017) *Grad-CAM*, ICCV.

*This repository is part of a bachelor thesis at Vilnius University Šiauliai Academy.*
