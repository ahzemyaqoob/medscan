"""Security self-check: `flask security-check` (plan step 7.4, D127).

Table 4.12 of the thesis lists 20 security controls (SC-01 ... SC-20). Most of them are proven by the
automated tests. This module checks the part that can be looked at on the RUNNING installation, with its real
settings and its real database, because a test with the test settings cannot see a wrong `.env`, a debug mode
switched on in `.flaskenv`, or an unpinned package that somebody added later.

What it does and does not do:
* It only reads. The probes are requests WITHOUT a login to the application's own test client; they are all
  refused, so nothing is written. No e-mail is sent. The AI model is not loaded for the probes.
* It never prints a secret (the secret key, the mail password, a password hash).
* Controls that need a logged-in user (SC-05 object-level check, SC-06 protected files) are not checked here:
  the automated tests prove them (docs/SECURITY_CHECKLIST.md names the tests).
* It does not run `pip-audit` (that needs the internet and its own environment; see SC-17 in the checklist).

Every function takes the application and returns one `Check` (the same small record as `flask demo-check`).
"""
import logging
import re
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from .demo_service import Check

# Public pages: everything else must refuse a visitor who is not logged in (SC-04).
PUBLIC_PATHS = {"/", "/login", "/register", "/register/doctor", "/reset-password", "/reset-password/<token>"}
ROLE_BLUEPRINTS = ("patient", "doctor", "admin")
ERROR_CODES = (400, 403, 404, 413, 500)
EXAMPLE_KEY = "paste-your-own-long-random-key-here"      # the text in .env.example

# Words that must not be a column name (SC-13, D48): the data minimisation promise.
FORBIDDEN_COLUMN_WORDS = ("birth", "dob", "address", "phone", "ssn", "passport", "national_id", "gender", "age")
# The audit log may hold only these columns: who, which case, which action, when (SC-15, D124).
AUDIT_COLUMNS = {"id", "user_id", "case_id", "target_user_id", "action", "created_at"}

# Patterns that would break SC-09 if they ever appeared in the code.
TEMPLATE_PATTERNS = (r"\|\s*safe\b", r"\{%\s*-?\s*autoescape\s+(?:false|off)", r"\bMarkup\(", r"render_template_string")
# SQL as a fixed text is fine (PRAGMA foreign_keys = ON); SQL built from variables is the problem:
# an f-string, or a text joined with + or % or .format(), inside execute() or text().
PYTHON_PATTERNS = (r"\b(?:execute|text)\(\s*f[\"']", r"\b(?:execute|text)\([^)\n]*[\"']\s*[%+]", r"\b(?:execute|text)\([^)\n]*[\"']\.format\(",
                   r"exec_driver_sql", r"render_template_string", r"\bMarkup\(", r"mark_safe", r"\|\s*safe\b")

LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def _root(app):
    return Path(app.root_path).parent


def _is_local(url):
    return any(f"//{host}" in url for host in LOCAL_HOSTS)


@contextmanager
def _quiet(app):
    """The first real request would start loading the AI model in the background. These probes do not
    need it, so the start is switched off for the moment (and restored)."""
    service = app.extensions.get("medscan_ai")
    before = getattr(service, "_warm_started", None)
    if service is not None:
        service._warm_started = True
    csrf_log = logging.getLogger("flask_wtf.csrf")           # "The CSRF token is missing" is the expected answer here
    level = csrf_log.level
    csrf_log.setLevel(logging.WARNING)
    try:
        yield
    finally:
        csrf_log.setLevel(level)
        if service is not None:
            service._warm_started = before


def _guard(function):
    """A check that crashes is reported as a failure of that check, not as a crash of the command."""
    def wrapper(app):
        try:
            return function(app)
        except Exception as e:                                   # noqa: BLE001 - the report must always finish
            number = function.__name__.replace("check_sc", "")
            return Check("fail", f"SC-{number}", f"the check itself failed: {type(e).__name__}: {e}")
    wrapper.__name__ = function.__name__
    wrapper.__doc__ = function.__doc__
    return wrapper


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# ------------------------------------------------------------------------------------ SC-01 .. SC-04
@_guard
def check_sc01(app):
    """SC-01: passwords are stored as scrypt hashes; minimum length; login page configured."""
    from werkzeug.security import generate_password_hash
    name = "SC-01 Passwords"
    if not generate_password_hash("probe").startswith("scrypt:"):
        return Check("fail", name, "the password hash method is not scrypt")
    minimum = app.config.get("PASSWORD_MIN_LENGTH", 0)
    if minimum < 8:
        return Check("fail", name, f"PASSWORD_MIN_LENGTH is {minimum}; the specification says at least 8")
    if not app.login_manager.login_view:
        return Check("fail", name, "no login page is set for visitors who are not logged in")
    from ..models import User
    try:
        with app.app_context():
            hashes = db.session.execute(select(User.password_hash)).scalars().all()
    except SQLAlchemyError:
        return Check("warn", name, f"scrypt, minimum {minimum} characters; the database has no user table yet (flask db upgrade)")
    bad = sum(1 for h in hashes if not str(h).startswith("scrypt:"))
    if bad:
        return Check("fail", name, f"{bad} of {len(hashes)} stored password(s) are not scrypt hashes")
    return Check("ok", name, f"scrypt, minimum {minimum} characters; all {len(hashes)} stored password(s) are scrypt hashes")


@_guard
def check_sc02(app):
    """SC-02: the session cookie and its lifetime."""
    c = app.config
    name = "SC-02 Session"
    problems = []
    if not c.get("SESSION_COOKIE_HTTPONLY"):
        problems.append("cookie is not HttpOnly")
    if c.get("SESSION_COOKIE_SAMESITE") != "Lax":
        problems.append(f"SameSite is {c.get('SESSION_COOKIE_SAMESITE')!r}, not 'Lax'")
    minutes = c["PERMANENT_SESSION_LIFETIME"].total_seconds() / 60
    if minutes > 30:
        problems.append(f"the session lasts {minutes:.0f} minutes, the specification says 30")
    if app.login_manager.session_protection != "strong":
        problems.append("session protection is not 'strong'")
    if c.get("REMEMBER_COOKIE_DURATION") and c["REMEMBER_COOKIE_DURATION"].total_seconds() > 0:
        problems.append("a 'remember me' cookie would be issued")
    if problems:
        return Check("fail", name, "; ".join(problems))
    secure = "Secure on" if c.get("SESSION_COOKIE_SECURE") else "Secure off (only for http on this computer, see SC-18)"
    return Check("ok", name, f"HttpOnly, SameSite=Lax, {minutes:.0f} minutes, protection strong, no remember-me cookie; {secure}")


@_guard
def check_sc03(app):
    """SC-03: login throttling settings."""
    c = app.config
    name = "SC-03 Login lock"
    tries, window, lock = c.get("LOGIN_MAX_FAILURES", 0), c.get("LOGIN_WINDOW_MINUTES", 0), c.get("LOGIN_LOCK_MINUTES", 0)
    if not (1 <= tries <= 10) or window <= 0 or lock <= 0:
        return Check("fail", name, f"LOGIN_MAX_FAILURES={tries}, window={window} min, lock={lock} min: not a usable limit")
    return Check("ok", name, f"{tries} wrong passwords within {window} minutes lock the e-mail address for {lock} minutes")


def _probe_url(rule):
    """An address that matches the rule: 1 for numbers and names, the first allowed word for a fixed list."""
    values = {}
    for argument in rule.arguments:
        converter = getattr(rule, "_converters", {}).get(argument)
        values[argument] = sorted(converter.items)[0] if getattr(converter, "items", None) else 1
    return rule.build(values, append_unknown=False)[1]


@_guard
def check_sc04(app):
    """SC-04: a visitor without a login is refused everywhere except on the public pages."""
    name = "SC-04 Role check"
    missing = [bp for bp in ROLE_BLUEPRINTS if not app.before_request_funcs.get(bp)]
    if missing:
        return Check("fail", name, f"no role check (before_request) on: {', '.join(missing)}")
    client = app.test_client()
    open_routes, requests = [], 0
    with _quiet(app):
        for rule in app.url_map.iter_rules():
            if rule.endpoint == "static" or rule.rule in PUBLIC_PATHS:
                continue
            for method in sorted(rule.methods & {"GET", "POST"}):
                requests += 1
                response = client.open(_probe_url(rule), method=method, data={} if method == "POST" else None)
                # 302 = sent to the login page, 400 = refused by the CSRF check, 401 = not authorised
                if response.status_code not in (302, 400, 401):
                    open_routes.append(f"{method} {rule.rule} answered {response.status_code}")
                elif response.status_code == 302 and "/login" not in response.headers.get("Location", ""):
                    open_routes.append(f"{method} {rule.rule} redirects to {response.headers.get('Location')}")
                response.close()
    if open_routes:
        return Check("fail", name, "a visitor without login gets through: " + "; ".join(open_routes[:4]))
    return Check("ok", name, f"{requests} requests without a login to every non-public route: all refused; "
                             "patient, doctor and admin have their role check")


# ------------------------------------------------------------------------------------ SC-07 .. SC-11
@_guard
def check_sc07(app):
    """SC-07: CSRF protection is on and a form without a token is refused."""
    name = "SC-07 CSRF"
    if not app.config.get("WTF_CSRF_ENABLED"):
        return Check("fail", name, "WTF_CSRF_ENABLED is off: forms from other websites would be accepted")
    with _quiet(app):
        response = app.test_client().post("/login", data={"email": "probe@example.org", "password": "probe-password"})
    status = response.status_code
    response.close()
    if status != 400:
        return Check("fail", name, f"a login form without a CSRF token answered {status}, expected 400")
    return Check("ok", name, "CSRF protection is on; a form without a token is refused with 400")


@_guard
def check_sc08(app):
    """SC-08: upload size limits and Pillow's decompression-bomb limit."""
    from PIL import Image
    name = "SC-08 Uploads"
    c = app.config
    limit, request_limit = c.get("MAX_UPLOAD_BYTES", 0), c.get("MAX_CONTENT_LENGTH")
    if not request_limit:
        return Check("fail", name, "MAX_CONTENT_LENGTH is not set: Flask would read a request of any size")
    if not (limit < request_limit <= limit + 1024 * 1024):
        return Check("fail", name, f"MAX_CONTENT_LENGTH ({request_limit}) is not just above the file limit ({limit})")
    if not Image.MAX_IMAGE_PIXELS:
        return Check("fail", name, "Pillow's decompression-bomb limit is switched off")
    return Check("ok", name, f"file limit {limit // (1024 * 1024)} MB, request limit set (413 above it), "
                             f"Pillow limit {Image.MAX_IMAGE_PIXELS:,} pixels")


def _scan(folder, pattern_list, suffix, skip=()):
    hits = []
    for path in sorted(Path(folder).rglob(f"*{suffix}")):
        if path.name in skip or "__pycache__" in path.parts:
            continue
        text = _read(path) or ""
        for pattern in pattern_list:
            for match in re.finditer(pattern, text):
                line = text.count("\n", 0, match.start()) + 1
                hits.append(f"{path.name}:{line}")
    return hits


@_guard
def check_sc09(app):
    """SC-09: no raw SQL and nothing marked 'safe' (an inspection of the code)."""
    name = "SC-09 Injection/XSS"
    if not app.select_jinja_autoescape("page.html"):
        return Check("fail", name, "Jinja auto-escaping is off for .html templates")
    app_folder = Path(app.root_path)
    hits = _scan(app_folder / "templates", TEMPLATE_PATTERNS, ".html")
    hits += _scan(app_folder, PYTHON_PATTERNS, ".py", skip=("security_service.py",))
    if hits:
        return Check("fail", name, "found: " + ", ".join(hits[:5]) + " (raw SQL or content marked as safe)")
    n_templates = len(list((app_folder / "templates").rglob("*.html")))
    n_python = len([p for p in app_folder.rglob("*.py") if "__pycache__" not in p.parts])
    return Check("ok", name, f"auto-escaping on; none of the {n_templates} templates and {n_python} Python files "
                             "marks text as safe or builds SQL from text")


@_guard
def check_sc10(app):
    """SC-10: security headers on a real response, and an integrity hash on every file from the CDN."""
    name = "SC-10 Headers"
    with _quiet(app):
        response = app.test_client().get("/login")
    headers = dict(response.headers)
    response.close()
    csp = headers.get("Content-Security-Policy", "")
    problems = []
    for needed in ("default-src 'self'", "frame-ancestors 'none'", "object-src 'none'", "base-uri 'self'", "form-action 'self'"):
        if needed not in csp:
            problems.append(f"CSP lacks {needed}")
    for forbidden in ("'unsafe-inline'", "'unsafe-eval'"):
        if forbidden in csp:
            problems.append(f"CSP allows {forbidden}")
    if headers.get("X-Content-Type-Options") != "nosniff":
        problems.append("no X-Content-Type-Options: nosniff")
    if headers.get("Referrer-Policy") != "same-origin":
        problems.append("Referrer-Policy is not same-origin")
    if "no-store" not in headers.get("Cache-Control", ""):
        problems.append("pages are not Cache-Control: no-store")
    # HSTS must appear when the cookie is Secure (HTTPS deployments) - checked by switching the setting for a moment
    from ..security import add_security_headers
    before = app.config.get("SESSION_COOKIE_SECURE")
    app.config["SESSION_COOKIE_SECURE"] = True
    try:
        with app.test_request_context("/"):
            secured = add_security_headers(app.response_class("probe"))
    finally:
        app.config["SESSION_COOKIE_SECURE"] = before
    if "Strict-Transport-Security" not in secured.headers:
        problems.append("no HSTS header when HTTPS is switched on")
    # every file from another site: an integrity hash, crossorigin, a fixed version, and only the CDN of the CSP
    cdn = app.config.get("CDN", "https://cdn.jsdelivr.net")
    external = 0
    for path in sorted((Path(app.root_path) / "templates").rglob("*.html")):
        for tag in re.findall(r"<(?:script|link)\b[^>]*>", _read(path) or "", flags=re.S):
            url = re.search(r"(?:src|href)=\"(https?://[^\"]+)\"", tag)
            if not url:
                continue
            external += 1
            if not url.group(1).startswith(cdn):
                problems.append(f"{path.name}: a file from another site ({url.group(1).split('/')[2]})")
            if 'integrity="sha384-' not in tag or "crossorigin=" not in tag:
                problems.append(f"{path.name}: {url.group(1).rsplit('/', 1)[-1]} has no integrity hash")
            if not re.search(r"@\d+\.\d+\.\d+", url.group(1)):
                problems.append(f"{path.name}: {url.group(1).rsplit('/', 1)[-1]} has no fixed version")
    if problems:
        return Check("fail", name, "; ".join(problems[:5]))
    return Check("ok", name, f"CSP without inline code, nosniff, referrer policy, no-store, HSTS under HTTPS; "
                             f"{external} CDN file(s), each with a fixed version and an integrity hash")


@_guard
def check_sc11(app):
    """SC-11: debug mode, own error pages, no technical details in an error page."""
    name = "SC-11 Errors"
    missing = [code for code in ERROR_CODES if code not in app.error_handler_spec.get(None, {})]
    if missing:
        return Check("fail", name, "no own error page for " + ", ".join(str(c) for c in missing))
    with _quiet(app):
        response = app.test_client().get("/this-page-does-not-exist-security-check")
    body = response.get_data(as_text=True)
    status = response.status_code
    response.close()
    if status != 404:
        return Check("fail", name, f"an unknown address answered {status}, expected 404")
    root = str(_root(app))
    for leak in ("Traceback", 'File "', root, root.replace("\\", "/"), "sqlalchemy", "werkzeug.exceptions"):
        if leak and leak in body:
            return Check("fail", name, f"the 404 page contains technical details ({leak[:20]!r})")
    if app.debug:
        where = "local" if _is_local(app.config["PUBLIC_URL"]) else "NOT local"
        level = "warn" if where == "local" else "fail"
        return Check(level, name, f"DEBUG MODE IS ON ({where} address): an error would show the code. "
                                  "Set FLASK_DEBUG=0 in .flaskenv, or do not use --debug")
    return Check("ok", name, "debug mode off; own pages for 400, 403, 404, 413, 500; the 404 page shows no code, SQL or path")


# ------------------------------------------------------------------------------------ SC-12 .. SC-20
@_guard
def check_sc12(app):
    """SC-12: secret key, and the secrets stay out of Git."""
    name = "SC-12 Secrets"
    root = _root(app)
    key = app.config.get("SECRET_KEY") or ""
    problems = []
    if len(key) < 32:
        problems.append("the secret key has fewer than 32 characters")
    if key == EXAMPLE_KEY:
        problems.append("the secret key is still the example text of .env.example")
    ignored = {line.strip() for line in (_read(root / ".gitignore") or "").splitlines()}
    if not ignored & {".env", ".env*", "*.env"}:
        problems.append(".gitignore does not list .env: the secrets could be uploaded to GitHub")
    if not ignored & {"instance/", "instance", "/instance/"}:
        problems.append(".gitignore does not list instance/: the patient data could be uploaded")
    example = _read(root / ".env.example") or ""
    for line in example.splitlines():
        match = re.match(r"\s*(MAIL_PASSWORD|MAIL_USERNAME|SECRET_KEY)=(.*)$", line)
        if match and match.group(1) != "SECRET_KEY" and match.group(2).strip() and "paste" not in match.group(2) and "your-" not in match.group(2):
            problems.append(f".env.example contains a value for {match.group(1)}")
        if match and match.group(1) == "SECRET_KEY" and match.group(2).strip() != EXAMPLE_KEY:
            problems.append(".env.example contains a real-looking secret key")
    if problems:
        return Check("fail", name, "; ".join(problems))
    return Check("ok", name, f"secret key set ({len(key)} characters, never shown); .env and instance/ are in .gitignore; "
                             ".env.example holds no secret")


@_guard
def check_sc13(app):
    """SC-13: no column for a date of birth, address, telephone number ... (data minimisation)."""
    name = "SC-13 Minimal data"
    from .. import models  # noqa: F401  (all tables are registered)
    found = [f"{table.name}.{column.name}" for table in db.metadata.tables.values() for column in table.columns
             if any(re.search(rf"(^|_){word}($|_)", column.name) or (len(word) > 4 and word in column.name)
                    for word in FORBIDDEN_COLUMN_WORDS)]
    if found:
        return Check("fail", name, "columns that hold more personal data than promised: " + ", ".join(found))
    n = sum(len(t.columns) for t in db.metadata.tables.values())
    return Check("ok", name, f"{len(db.metadata.tables)} tables, {n} columns: no date of birth, address, telephone, age or national number")


@_guard
def check_sc14(app):
    """SC-14: the REST API (and its tokens) is NOT implemented (D120): nothing of it may exist half-way."""
    name = "SC-14 API tokens"
    api_routes = [rule.rule for rule in app.url_map.iter_rules() if rule.rule.startswith("/api")]
    from .. import models  # noqa: F401
    if api_routes or "api_token" in db.metadata.tables:
        return Check("fail", name, "part of the API exists although it was cancelled (D120): "
                                   + ", ".join(api_routes[:3] + (["table api_token"] if "api_token" in db.metadata.tables else [])))
    return Check("ok", name, "not implemented (D120, future work): there is no /api route and no api_token table to attack")


@_guard
def check_sc15(app):
    """SC-15: reports are signed; the audit log holds only who, what and when."""
    name = "SC-15 Accountability"
    from .. import models  # noqa: F401
    tables = db.metadata.tables
    if "audit_log" not in tables or "report" not in tables:
        return Check("fail", name, "the audit_log or the report table is missing")
    extra = {c.name for c in tables["audit_log"].columns} - AUDIT_COLUMNS
    if extra:
        return Check("fail", name, "the audit log has columns beyond who, case, action and time: " + ", ".join(sorted(extra)))
    report = tables["report"].columns
    if "doctor_id" not in report or "created_at" not in report or report["doctor_id"].nullable:
        return Check("fail", name, "a report does not always record the signing doctor and the time")
    return Check("ok", name, "every report records its doctor and time (not nullable); the audit log holds only "
                             "user, case, action and time: no names, no medical content")


@_guard
def check_sc16(app):
    """SC-16: the model file matches the checksum in .env; weights are loaded with weights_only=True."""
    from .ai_service import sha256_of
    name = "SC-16 AI model"
    root = _root(app)
    for source in ("app/services/ai_service.py", "ml/predict.py"):
        text = _read(root / source)
        if text is not None and "torch.load" in text and "weights_only=True" not in text:
            return Check("fail", name, f"{source} loads the weights without weights_only=True")
    expected = app.config.get("MODEL_SHA256", "")
    weights = Path(app.config["MODEL_DIR"]) / "medscan_model.pt"
    if not weights.is_file():
        return Check("warn", name, f"{weights.name} is not in {app.config['MODEL_DIR']}: the AI is off (cases go to 'AI Failed')")
    if not expected:
        return Check("warn", name, "MODEL_SHA256 is empty in .env: the AI is off until `flask model-info` is run and the line copied")
    actual = sha256_of(weights)
    if actual != expected:
        return Check("fail", name, "the model file does NOT match MODEL_SHA256: it was changed or replaced (the AI stays off)")
    return Check("ok", name, f"the model file matches MODEL_SHA256 (version {actual[:12]}); loaded with weights_only=True")


@_guard
def check_sc17(app):
    """SC-17: every package is pinned to one version (the vulnerability scan itself: see the checklist)."""
    name = "SC-17 Dependencies"
    text = _read(_root(app) / "requirements.txt")
    if text is None:
        return Check("fail", name, "requirements.txt is missing")
    loose, pinned = [], 0
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if re.fullmatch(r"[A-Za-z0-9_.\-\[\]]+==[A-Za-z0-9_.\-+]+", line):
            pinned += 1
        else:
            loose.append(line)
    if loose:
        return Check("fail", name, "not pinned to one version: " + ", ".join(loose[:4]))
    return Check("ok", name, f"{pinned} packages, each pinned with ==. Known vulnerabilities: run pip-audit "
                             "(docs/SECURITY_CHECKLIST.md, SC-17)")


@_guard
def check_sc18(app):
    """SC-18: encrypted transport: HTTPS settings agree with each other, e-mail uses TLS."""
    name = "SC-18 Transport"
    c = app.config
    url = c["PUBLIC_URL"]
    problems = []
    if url.startswith("https://") and not c.get("SESSION_COOKIE_SECURE"):
        problems.append("PUBLIC_URL is https but the session cookie is not Secure (set HTTPS=1 in .env)")
    if c.get("SESSION_COOKIE_SECURE") and url.startswith("http://"):
        problems.append("HTTPS=1 but PUBLIC_URL starts with http://: the links in e-mails would be wrong")
    if not url.startswith("https://") and not _is_local(url):
        problems.append(f"PUBLIC_URL {url} is not https and not this computer: traffic would be readable on the network")
    if c.get("MAIL_SERVER") and not c.get("MAIL_USE_TLS"):
        problems.append("MAIL_SERVER is set but MAIL_USE_TLS is off: e-mail would travel unencrypted")
    if problems:
        return Check("fail", name, "; ".join(problems))
    mail = f"e-mail with TLS to {c['MAIL_SERVER']}" if c.get("MAIL_SERVER") else "e-mail only printed in the terminal"
    if url.startswith("https://"):
        return Check("ok", name, f"HTTPS with a Secure cookie and HSTS; {mail}")
    return Check("ok", name, f"http only on this computer ({url}); a server others can reach needs https and HTTPS=1; {mail}")


@_guard
def check_sc19(app):
    """SC-19: all data is in instance/ (so a copy of that folder is a complete backup)."""
    name = "SC-19 Backup"
    root = Path(app.instance_path)                       # the folder the application itself calls its instance folder
    uri = str(app.config.get("SQLALCHEMY_DATABASE_URI", ""))
    if not uri.startswith("sqlite:///"):
        return Check("warn", name, "the database is not a SQLite file; a copy of instance/ is not a complete backup")
    database = Path(uri.replace("sqlite:///", "", 1))
    outside = [folder for folder in (app.config["UPLOAD_FOLDER"], app.config["REPORT_FOLDER"], database)
               if root.resolve() not in Path(folder).resolve().parents]
    if outside:
        return Check("fail", name, "data outside instance/ would be missing from a backup: " + ", ".join(str(p) for p in outside))
    if not database.is_file():
        return Check("warn", name, "instance/medscan.db does not exist yet (flask db upgrade)")
    files = sum(1 for p in root.rglob("*") if p.is_file())
    return Check("ok", name, f"database, uploads and reports are all inside instance/ ({files} file{'s' if files != 1 else ''}, "
                             f"database {database.stat().st_size // 1024} KB): copy that folder to make a backup")


@_guard
def check_sc20(app):
    """SC-20: password-reset links: lifetime, resend limit, and the address in e-mails comes from a setting."""
    name = "SC-20 Reset links"
    c = app.config
    minutes, resend = c.get("PASSWORD_RESET_MINUTES", 0), c.get("PASSWORD_RESET_RESEND_MINUTES", 0)
    if not (0 < minutes <= 30):
        return Check("fail", name, f"a reset link is valid for {minutes} minutes; the specification says at most 30")
    if resend < 5:
        return Check("fail", name, f"a reset e-mail may be sent every {resend} minutes; the specification says at most one per 5")
    if not str(c.get("PUBLIC_URL", "")).startswith(("http://", "https://")):
        return Check("fail", name, "PUBLIC_URL is not an http(s) address: the links in e-mails would be broken")
    return Check("ok", name, f"links valid {minutes} minutes, one e-mail per account per {resend} minutes, "
                             f"addresses in e-mails come from PUBLIC_URL ({c['PUBLIC_URL']}), not from the request")


CHECKS = (check_sc01, check_sc02, check_sc03, check_sc04, check_sc07, check_sc08, check_sc09, check_sc10, check_sc11,
          check_sc12, check_sc13, check_sc14, check_sc15, check_sc16, check_sc17, check_sc18, check_sc19, check_sc20)

# Controls that need a logged-in user: proven by the automated tests, not by this command.
TESTS_ONLY = ("SC-05", "SC-06")


def check_security(app):
    """All live checks, in the order of Table 4.12. Reads only."""
    return [check(app) for check in CHECKS]
