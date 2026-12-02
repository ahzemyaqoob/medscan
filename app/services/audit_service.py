"""
audit_service: the audit log (thesis SC-15, NFR-28; plan step 7.3, D124).

It answers "who did what, to which case or account, and when" for the administrator, and it records nothing
about the content: no diagnosis, no notes, no AI output, no image (D48). Two kinds of line exist:

* **Changes** (review started / returned / submitted, case cancelled, account approved / rejected / deactivated /
  reactivated): written with `record()` inside the same transaction as the change, so a change without its
  audit line cannot happen (D91).
* **Looking** (a doctor opens a case page, an X-ray or heat-map, or a PDF report): written with `record_access()`.
  The same doctor opening the same case again within AUDIT_REPEAT_MINUTES adds no new line, so reloading a page
  does not flood the log (D124). A failing log write never blocks the doctor; it is reported in the error log.
  Patients looking at their own cases are not recorded: nobody is protected by that, and the log stays readable.

The page for the administrator (`search`) shows no patient name: a patient appears only as "Patient" (D21).
"""
import math
from datetime import timedelta

from flask import current_app
from sqlalchemy import func, insert, literal, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import AuditLog, User, utc_now

MAX_NUMBER = 2**31 - 1                                      # larger than any id the database will ever hold
READ_ACTIONS = ("case_viewed", "image_viewed", "report_downloaded")
ACCOUNT_ACTIONS = ("user_approved", "user_rejected", "user_deactivated", "user_reactivated")

LABELS = {
    "case_viewed": "Opened the case page",
    "image_viewed": "Opened the X-ray image or heat-map",
    "report_downloaded": "Downloaded the PDF report",
    "review_started": "Started the review",
    "case_released": "Returned the case to the queue",
    "review_submitted": "Submitted the result",
    "case_cancelled": "Cancelled the case",
    "user_approved": "Approved the registration of",
    "user_rejected": "Rejected the registration of",
    "user_deactivated": "Deactivated the account of",
    "user_reactivated": "Reactivated the account of",
}
# the filter menu: (heading, actions)
GROUPS = (
    ("Looking at a case", ("case_viewed", "image_viewed", "report_downloaded")),
    ("Reviewing", ("review_started", "case_released", "review_submitted", "case_cancelled")),
    ("Accounts", ACCOUNT_ACTIONS),
)


def record(user_id, action, case_id=None, target_user_id=None):
    """Add one audit line to the current transaction; the caller commits (D91). No content (D48)."""
    if action not in AuditLog.ACTIONS:
        raise ValueError(f"unknown audit action: {action}")
    db.session.add(AuditLog(user_id=user_id, case_id=case_id, target_user_id=target_user_id, action=action))


def record_access(user, case_id, action):
    """A doctor looked at a case (page, image or PDF). One line per user, case and action within
    AUDIT_REPEAT_MINUTES. If the line cannot be written, the page is still shown and the error is logged.

    The check and the insert are ONE statement (`INSERT ... SELECT ... WHERE NOT EXISTS`, step 7.6, D125): a case page
    makes the browser fetch the X-ray and the heat-map at the same moment, and a separate "look first, then insert"
    let both requests find nothing and write a line each, so the page showed the same look twice."""
    if action not in READ_ACTIONS:
        raise ValueError(f"not an access action: {action}")
    try:
        now = utc_now()
        since = now - timedelta(minutes=current_app.config["AUDIT_REPEAT_MINUTES"])
        recent = select(AuditLog.id).where(AuditLog.user_id == user.id, AuditLog.case_id == case_id,
                                           AuditLog.action == action, AuditLog.created_at >= since)
        new_line = select(literal(user.id), literal(case_id), literal(action), literal(now)).where(~recent.exists())
        db.session.execute(insert(AuditLog).from_select(["user_id", "case_id", "action", "created_at"], new_line))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("audit line (%s, case %s) could not be written", action, case_id)


# ------------------------------------------------------------------------------ the page (P19, US-29)
def staff():
    """Doctors and administrators for the 'Who' filter. Patients are not listed (D21)."""
    return db.session.execute(select(User).where(User.role.in_(("doctor", "admin")))
                              .order_by(User.full_name, User.id)).scalars().all()


def _whole_number(value):
    """A positive whole number from the address (a leading # is allowed: "#5"), otherwise None. Numbers too big for
    the database are refused too, so a silly address is never an error page."""
    try:
        number = int(str(value).strip().lstrip("#"))
    except (TypeError, ValueError):
        return None
    return number if 0 < number <= MAX_NUMBER else None


def parse_filters(args):
    """The filters from the address. A wrong value is not an error page; it simply means 'no filter'."""
    action = args.get("action", "")
    days = _whole_number(args.get("days"))
    return {
        "action": action if action in AuditLog.ACTIONS else "",
        "who": _whole_number(args.get("who")),
        "case": _whole_number(args.get("case")),
        "days": days if days in current_app.config["AUDIT_DAYS_CHOICES"] else None,
        "page": _whole_number(args.get("page")) or 1,
    }


def _name(user, deleted_text):
    if user is None:
        return deleted_text
    return f"Dr {user.full_name}" if user.role == "doctor" else user.full_name


def _who(row):
    """Who acted. A patient is only "Patient": the administrator must not learn which patient has which case (D21)."""
    if row.user is None:
        return "Deleted account"
    if row.user.role == "patient":
        return "Patient"
    if row.user.role == "admin":
        return f"{row.user.full_name} (administrator)"
    return _name(row.user, "Deleted account")


def _what(row):
    text = LABELS.get(row.action, row.action)
    if row.action in ACCOUNT_ACTIONS:
        return f"{text} {_name(row.target, 'a deleted account')}"
    return text


def _case(row):
    if row.case_id is not None:
        return f"#{row.case_id}"
    return "–" if row.action in ACCOUNT_ACTIONS else "case deleted"


def search(filters):
    """P19: the audit lines, newest first, one page. Returns {"rows", "page", "pages", "total"}.
    Each row has only what the page may show: time, who, what, case (D21, D48)."""
    where = []
    if filters["action"]:
        where.append(AuditLog.action == filters["action"])
    if filters["who"]:
        where.append(AuditLog.user_id == filters["who"])
    if filters["case"]:
        where.append(AuditLog.case_id == filters["case"])
    if filters["days"]:
        where.append(AuditLog.created_at >= utc_now() - timedelta(days=filters["days"]))
    size = current_app.config["AUDIT_PAGE_SIZE"]
    total = db.session.execute(select(func.count()).select_from(AuditLog).where(*where)).scalar()
    pages = max(1, math.ceil(total / size))
    page = min(filters["page"], pages)
    lines = db.session.execute(
        select(AuditLog).where(*where).options(joinedload(AuditLog.user), joinedload(AuditLog.target))
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(size).offset((page - 1) * size)
    ).scalars().all()
    rows = [{"time": r.created_at, "who": _who(r), "role": r.user.role if r.user else None,
             "what": _what(r), "case": _case(r)} for r in lines]
    return {"rows": rows, "page": page, "pages": pages, "total": total}
