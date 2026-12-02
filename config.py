"""
MedScan configuration.

All values that the thesis requires to be *settings* (NFR-31) are defined here, together with the
security settings of Section 4.5 (Table 4.12). Secrets are never written in this file: they are read
from environment variables, which are loaded from the file `.env` (not in Git, NFR-29).
"""
import os
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"          # database + uploaded files, outside the web folder (D46)


class Config:
    # ---- secrets (SC-12, NFR-29) -------------------------------------------------------------
    SECRET_KEY = os.environ.get("SECRET_KEY")        # checked in create_app(): no key -> no start

    # ---- database (D42) ---------------------------------------------------------------------
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", f"sqlite:///{INSTANCE_DIR / 'medscan.db'}")
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # ---- files (D46) ------------------------------------------------------------------------
    UPLOAD_FOLDER = INSTANCE_DIR / "uploads"         # X-rays (+ heat-maps from Phase 4)
    REPORT_FOLDER = INSTANCE_DIR / "reports"         # PDF reports (Phase 5)

    # ---- upload limits (US-04, D30, D58, SC-08) ---------------------------------------------
    MAX_UPLOAD_BYTES = 10 * 1024 * 1024              # 10 MB per X-ray file
    # The whole request may be slightly larger than the file (form fields, multipart headers).
    # Larger requests are refused by Flask before they are read (HTTP 413). Flask's default: no limit.
    MAX_CONTENT_LENGTH = MAX_UPLOAD_BYTES + 512 * 1024

    # ---- sessions (D56, SC-02, NFR-23) -------------------------------------------------------
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=int(os.environ.get("SESSION_MINUTES", 30)))
    SESSION_REFRESH_EACH_REQUEST = True              # the 30 minutes count from the last request
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("HTTPS", "0") == "1"   # set HTTPS=1 when served over HTTPS
    REMEMBER_COOKIE_DURATION = timedelta(seconds=0)  # no "remember me" cookie is ever issued

    # ---- business rules that must be settings, not code (NFR-31) ------------------------------
    URGENCY_THRESHOLD = 0.70                         # Table 3.4 (used from Phase 4)
    OVERDUE_HOURS = 24                               # US-21 (Phase 5)
    LOGIN_MAX_FAILURES = 5                           # SC-03, NFR-26, D57: failed logins per e-mail ...
    LOGIN_WINDOW_MINUTES = 15                        # ... within this time start ...
    LOGIN_LOCK_MINUTES = 15                          # ... a pause of this length (step 5.11)
    LOGIN_WARN_AFTER = 2                             # from this many wrong passwords on, the page counts the attempts left (D119)
    PASSWORD_MIN_LENGTH = 8                          # US-01, D31
    STATS_DAYS_CHOICES = (7, 14, 30, 90)             # periods of the 'cases per day' chart (US-26, step 5.5)
    STATS_DEFAULT_DAYS = 14
    AUDIT_PAGE_SIZE = 50                             # lines per page of the audit log (step 7.3, D124)
    AUDIT_REPEAT_MINUTES = 10                        # the same doctor opening the same case again adds no new line
    AUDIT_DAYS_CHOICES = (1, 7, 30, 90)              # period filter of the audit log

    # ---- AI pre-screening (Phase 4: UC06, T2/T3, SC-16, D63) ---------------------------------
    # The model files (medscan_model.pt + model_config.json) from Phase 1 are in ml/models/.
    MODEL_DIR = Path(os.environ.get("MODEL_DIR", BASE_DIR / "ml" / "models"))
    DEMO_IMAGES_DIR = Path(os.environ.get("DEMO_IMAGES_DIR", BASE_DIR / "ml" / "data" / "demo_images"))   # sample X-rays for seed-demo (D121)
    # Expected SHA-256 of medscan_model.pt. `flask model-info` prints it; copy it into .env.
    # Not set or not matching -> the AI is switched off and every new case takes the AI-Failed path (T3).
    MODEL_SHA256 = os.environ.get("MODEL_SHA256", "").strip().lower()
    AI_ENABLED = os.environ.get("AI_ENABLED", "1") == "1"
    AI_TIMEOUT_SECONDS = int(os.environ.get("AI_TIMEOUT_SECONDS", 30))   # UC06 1a: error or time-out -> T3

    # ---- password reset (US-28, SC-20) -------------------------------------------------------
    PASSWORD_RESET_MINUTES = 30                      # the e-mailed link expires after 30 minutes
    PASSWORD_RESET_RESEND_MINUTES = 5                # at most one reset e-mail per account in 5 minutes

    # ---- e-mail (notification_service) --------------------------------------------------------
    # Empty MAIL_SERVER = development mode: e-mails are printed in the terminal, not sent.
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "1") == "1"   # SMTP with TLS (SC-18)
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")             # secret: only in .env
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", "MedScan <no-reply@medscan.example>")
    MAIL_TIMEOUT_SECONDS = int(os.environ.get("MAIL_TIMEOUT_SECONDS", 10))   # a slow mail server must not freeze a click
    # Pause between the copies of one alert (E2 goes to every active doctor). 0 = none. Mailtrap's free sandbox
    # accepts one e-mail per 10 seconds, so set 10 there; a real mail server needs no pause (D112).
    MAIL_MIN_INTERVAL_SECONDS = float(os.environ.get("MAIL_MIN_INTERVAL_SECONDS", 0))
    # Address that the links in e-mails point to. It is a setting, never taken from the browser's Host header,
    # because a forged Host header could otherwise put an attacker's address into a reset e-mail (D107, SC-20).
    PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://127.0.0.1:5000").strip().rstrip("/")

    # ---- display ----------------------------------------------------------------------------
    DISPLAY_TIMEZONE = os.environ.get("DISPLAY_TIMEZONE", "Europe/Vilnius")   # stored times are UTC (D47)
    CLINIC_NAME = os.environ.get("CLINIC_NAME", "MedScan demo clinic")

    # ---- forms / CSRF (SC-07) ----------------------------------------------------------------
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = None                       # token valid for the whole session

    # ---- security headers (D64, SC-10) -------------------------------------------------------
    CDN = "https://cdn.jsdelivr.net"
    CONTENT_SECURITY_POLICY = (
        "default-src 'self'; "
        f"script-src 'self' {CDN}; "
        f"style-src 'self' {CDN}; "
        "img-src 'self' data: blob:; "               # data: = Bootstrap's built-in icons, blob: = upload preview
        "font-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test-secret-key-only-for-pytest"
    SQLALCHEMY_DATABASE_URI = "sqlite://"            # in memory
    PUBLIC_URL = "http://localhost"                  # what the Flask test client calls itself
    WTF_CSRF_ENABLED = False                         # most tests post forms directly; CSRF has its own test
    DEMO_IMAGES_DIR = BASE_DIR / "no-such-demo-images"   # the tests never depend on images on the author's computer
