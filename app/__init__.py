"""
MedScan web application - application factory.

Run it with:  flask run          (FLASK_APP=app is set in the file .flaskenv)
Architecture: thesis Section 4.1, Figure 4.1.
"""
import logging
from zoneinfo import ZoneInfo

from flask import Flask, render_template
from sqlalchemy import event
from sqlalchemy.engine import Engine

from config import Config
from .extensions import csrf, db, login_manager, mail, migrate
from .security import PageOnlySessionInterface, add_security_headers


@event.listens_for(Engine, "connect")
def _sqlite_foreign_keys(dbapi_connection, connection_record):
    """SQLite checks foreign keys (ON DELETE CASCADE / RESTRICT) only when this is switched on."""
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()


# Every log line has the time, the level, the route (the endpoint name, e.g. patient.upload; never the address, which can
# hold a reset token) and the message, which names the case number but no name, e-mail address, diagnosis or image (NFR-33).
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s [%(route)s]: %(message)s"


class RouteFilter(logging.Filter):
    """Adds the endpoint of the request that is being handled to the log record ("-" outside a request)."""
    def filter(self, record):
        from flask import has_request_context, request
        record.route = (request.endpoint if has_request_context() else None) or "-"
        return True


def create_app(config_class=Config):
    app = Flask(__name__, instance_path=str(config_class.UPLOAD_FOLDER.parent))
    app.config.from_object(config_class)

    # No secret key -> no start (SC-12, NFR-29). The key signs the session cookie.
    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY is not set. Create the file .env from .env.example (see docs/PHASE3_GUIDE.md).")

    # The links in e-mails come from this setting (D107). A value without http(s):// would produce broken links.
    if not app.config["PUBLIC_URL"].startswith(("http://", "https://")):
        raise RuntimeError("PUBLIC_URL must start with http:// or https:// (for example http://127.0.0.1:5000).")

    # folders for the database and the uploaded files (outside the web folder, D46)
    for folder in (app.config["UPLOAD_FOLDER"], app.config["REPORT_FOLDER"]):
        folder.mkdir(parents=True, exist_ok=True)

    # extensions
    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)        # batch mode: needed for SQLite migrations
    login_manager.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)

    from . import models  # noqa: F401  (registers the tables)

    @login_manager.user_loader
    def load_user(session_id):
        """The session holds '<id>:<password fingerprint>'. After a password change or reset the
        fingerprint no longer matches, so every other session is logged out (D80)."""
        user_id, _, fingerprint = str(session_id).partition(":")
        user = db.session.get(models.User, int(user_id)) if user_id.isdigit() else None
        if user is None or fingerprint != user.password_fingerprint:
            return None
        return user

    # blueprints = the routes layer (Table 4.1)
    from .auth import bp as auth_bp
    from .patient import bp as patient_bp
    from .doctor import bp as doctor_bp
    from .admin import bp as admin_bp
    app.register_blueprint(auth_bp)                       # no URL prefix: /, /login, /register, /profile
    app.register_blueprint(patient_bp, url_prefix="/patient")
    app.register_blueprint(doctor_bp, url_prefix="/doctor")
    app.register_blueprint(admin_bp, url_prefix="/admin")

    app.after_request(add_security_headers)
    app.session_interface = PageOnlySessionInterface()            # D86
    _register_error_pages(app)
    _register_template_helpers(app)

    from .services import ai_service
    ai_service.init_app(app)                              # model loaded once, in the background (D87)

    from .cli import register_cli
    register_cli(app)

    if not app.debug and not app.testing:
        logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
        for handler in logging.getLogger().handlers:
            handler.addFilter(RouteFilter())
    return app


def _register_error_pages(app):
    """Own error pages without technical details (SC-11, page P06)."""
    messages = {
        400: ("Bad request", "The request could not be processed. If you submitted a form, please reload the page and try again."),
        403: ("No permission", "Your account is not allowed to use this function."),
        404: ("Not found", "This page or record does not exist."),
        413: ("File too large", "The upload is larger than allowed. X-ray images may be at most 10 MB."),
        500: ("Something went wrong", "An unexpected error occurred. Please try again later."),
    }
    for code, (title, text) in messages.items():
        if code == 403:
            continue                                      # has its own handler below (D102)
        def handler(error, code=code, title=title, text=text):
            if code == 500:
                db.session.rollback()                     # leave the database consistent (SC-11)
            if code == 413:                               # the limit is a setting (NFR-31): the text names the real one
                mb = app.config["MAX_UPLOAD_BYTES"] // (1024 * 1024)
                text = f"The upload is larger than allowed. X-ray images may be at most {mb} MB."
            return render_template("errors/error.html", code=code, title=title, text=text), code
        app.register_error_handler(code, handler)

    @app.errorhandler(403)
    def forbidden(error):
        """D102: a user who types the address of another role's page is told in plain words whose page it
        is and is taken back to their own start page. Status and rule are unchanged (wrong role -> 403)."""
        from flask import request
        from flask_login import current_user
        from .auth.routes import start_page_for
        owner = {"patient": "patients", "doctor": "doctors", "admin": "administrators"}.get(request.blueprint)
        you = {"patient": "a patient", "doctor": "a doctor", "admin": "an administrator"}
        title, text = messages[403]
        context = {}
        if owner and current_user.is_authenticated:
            title = f"This page is for {owner} only"
            text = (f"You are signed in as {you[current_user.role]}, so MedScan does not show you this page. "
                    "Your own pages are in the menu at the top.")
            context = {"primary_url": start_page_for(current_user), "primary_label": "Go to my start page"}
        return render_template("errors/error.html", code=403, title=title, text=text, **context), 403


def _register_template_helpers(app):
    tz = ZoneInfo(app.config["DISPLAY_TIMEZONE"])

    @app.template_filter("localtime")
    def localtime(value, fmt="%Y-%m-%d %H:%M"):
        """Stored times are UTC (D47); show them in the clinic's time zone."""
        if value is None:
            return "—"
        from datetime import timezone
        return value.replace(tzinfo=timezone.utc).astimezone(tz).strftime(fmt)

    @app.template_filter("waited")
    def waited(start, end=None):
        """Time between two UTC timestamps (default: until now), e.g. "35 min", "5 h", "2 d 3 h"."""
        if start is None:
            return "—"
        from .models import utc_now
        minutes = max(0, int(((end or utc_now()) - start).total_seconds() // 60))
        if minutes < 60:
            return f"{minutes} min"
        hours = minutes // 60
        return f"{hours} h" if hours < 24 else f"{hours // 24} d {hours % 24} h"

    @app.template_test("overdue")
    def overdue(case):
        """{% if case is overdue %} (US-21, D116): the rule lives in case_service.is_overdue only."""
        from .services.case_service import is_overdue
        return is_overdue(case)

    @app.template_filter("duration")
    def duration(seconds):
        """A length of time for the statistics: "35 min", "6.4 h", "3.2 d" (None: no data yet)."""
        if seconds is None:
            return "–"
        minutes = seconds / 60
        if minutes < 1:
            return "< 1 min"
        if minutes < 60:
            return f"{int(minutes)} min"
        hours = minutes / 60
        return f"{hours:.1f} h" if hours < 48 else f"{hours / 24:.1f} d"

    @app.template_filter("pct")
    def pct(value):
        """Confidence as a whole percentage, rounded down (D89)."""
        from .services.case_service import percent
        return f"{percent(value)} %"

    @app.context_processor
    def globals_for_templates():
        return {"clinic_name": app.config["CLINIC_NAME"], "max_upload_mb": app.config["MAX_UPLOAD_BYTES"] // (1024 * 1024)}
