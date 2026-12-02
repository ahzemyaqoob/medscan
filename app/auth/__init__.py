"""auth blueprint (no URL prefix): home, log in/out, registration, profile (Table 4.1)."""
from flask import Blueprint

bp = Blueprint("auth", __name__)

from . import routes  # noqa: E402,F401
