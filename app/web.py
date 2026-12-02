"""Small helpers shared by the routes."""
from urllib.parse import urlsplit

from flask import flash


def show_error(form, error):
    """Show a ServiceError directly below its form field (D79); without a field, at the top of the page."""
    field = getattr(form, error.field, None) if error.field else None
    if field is not None:
        field.errors = list(field.errors) + [str(error)]
    else:
        flash(str(error), "danger")


def safe_next(target):
    """Return `target` only if it is a path on this site (no other host), else None.
    Prevents 'open redirects', where a link would send users to another website after login."""
    if not target:
        return None
    parts = urlsplit(target)
    if parts.scheme or parts.netloc or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    return target
