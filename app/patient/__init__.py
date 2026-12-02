"""patient blueprint (/patient): upload, own cases, result (Table 4.1)."""
from flask import Blueprint

from ..security import require_role

bp = Blueprint("patient", __name__)
require_role(bp, "patient")          # every /patient route: login + role "patient" (SC-04)

from . import routes  # noqa: E402,F401
