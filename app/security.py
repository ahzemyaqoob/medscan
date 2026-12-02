"""
Cross-cutting security (thesis Section 4.5, Figure 4.1 "Security" column).

- require_role(): deny-by-default role check for a whole blueprint (SC-04, D69)
- add_security_headers(): security headers on every response (SC-10, D64)
- PageOnlySessionInterface: only pages rewrite the session cookie, never files (SC-02, D86)
"""
from flask import abort, current_app, request
from flask.sessions import SecureCookieSessionInterface
from flask_login import current_user


class PageOnlySessionInterface(SecureCookieSessionInterface):
    """The session lives in a signed cookie. By default Flask re-sends that cookie with EVERY response
    of a permanent session, including style sheets, fonts and X-ray images, to slide the 30-minute timeout.
    A browser loads those files in parallel. When the user moves on (log out, follow a link) while files
    of the previous page are still loading, a late file response carries the OLD cookie and overwrites the
    new one: a just-added message disappears, and in the worst case a session ended by logging out comes
    back. So files never write the cookie unless they changed the session; pages (HTML, including redirects)
    still refresh it, which keeps the 30-minute inactivity timeout (D56)."""

    def save_session(self, app, session, response):
        if not session.modified and response.mimetype != "text/html":
            return
        super().save_session(app, session, response)


def require_role(blueprint, role):
    """Check login and role for EVERY route of a blueprint, in one place.

    Registered with blueprint.before_request, so a route added later cannot be left
    unprotected by a forgotten decorator.
      not logged in -> login page (Flask-Login)
      wrong role    -> 403 Forbidden (Section 3.3)
    """
    @blueprint.before_request
    def _check():
        if not current_user.is_authenticated:
            return current_app.login_manager.unauthorized()
        if current_user.role != role:
            abort(403)


def add_security_headers(response):
    """Security headers for every response (SC-10)."""
    cfg = current_app.config
    response.headers.setdefault("Content-Security-Policy", cfg["CONTENT_SECURITY_POLICY"])
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if cfg.get("SESSION_COOKIE_SECURE"):          # only when the site is served over HTTPS (SC-18)
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    # Pages, X-ray images and PDF reports with personal data must not be stored in the browser cache of a shared
    # computer. Overrides Flask's default for files ("no-cache" = may be stored, must be re-checked).
    if request.blueprint and (response.mimetype in ("text/html", "application/pdf")
                              or response.mimetype.startswith("image/")):
        response.headers["Cache-Control"] = "no-store"
    return response
