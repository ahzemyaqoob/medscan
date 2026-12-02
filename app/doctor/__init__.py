"""doctor blueprint (/doctor): review queue, review, release (Table 4.1). Built in Phase 4."""
from flask import Blueprint

from ..security import require_role

bp = Blueprint("doctor", __name__)
require_role(bp, "doctor")           # every /doctor route: login + role "doctor" (SC-04)

from . import routes  # noqa: E402,F401
