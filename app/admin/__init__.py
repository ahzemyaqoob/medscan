"""admin blueprint (/admin): users, doctor approvals, case list, statistics (Table 4.1)."""
from flask import Blueprint

from ..security import require_role

bp = Blueprint("admin", __name__)
require_role(bp, "admin")            # every /admin route: login + role "admin" (SC-04)

from . import routes  # noqa: E402,F401
