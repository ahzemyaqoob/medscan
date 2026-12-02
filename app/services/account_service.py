"""
account_service: registration, login, profile, password reset, approval, deactivation (Table 4.1).

Account states and transitions: thesis Table 3.3 and Figure 3.1.
"""
import hashlib
from datetime import timedelta

from email_validator import EmailNotValidError, validate_email
from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import delete, func, or_, update
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from ..models import LoginThrottle, Prediction, Report, User, XrayCase, utc_now
from . import ServiceError
from . import audit_service, notification_service

# Used when the e-mail is unknown, so that a failed login takes the same time either way
# (otherwise the response time would reveal which e-mails are registered, D76).
_DUMMY_HASH = generate_password_hash("not-a-real-password")

STATUS_MESSAGES = {     # shown only AFTER the correct password was entered (US-02)
    "pending": "Your doctor account is waiting for approval by the administrator.",
    "rejected": "Your doctor registration was not approved. Please contact the clinic.",
    "deactivated": "Your account has been deactivated. Please contact the clinic.",
}
GENERIC_LOGIN_ERROR = "Invalid e-mail or password."
# shown while logging in is paused (D119). It names the reason, because the pause applies to any e-mail address
# in the same way, so it tells a stranger nothing about which accounts exist.
LOCKED_LOGIN_ERROR = "Too many wrong passwords. Logging in with this e-mail address is paused for {minutes} minutes."


# ---------------------------------------------------------------------- e-mail addresses
def normalise_email(email):
    return (email or "").strip().lower()


def check_email(email):
    """One rule for every place that creates an account (web forms and `flask create-admin`, D78).
    Reserved names such as `.test`, `.local` or `.localhost` are refused: they can never receive
    e-mail, and MedScan must be able to send e-mails (result ready, password reset)."""
    try:
        return validate_email(normalise_email(email), check_deliverability=False).normalized.lower()
    except EmailNotValidError as e:
        raise ServiceError(f"This e-mail address is not valid: {e}", field="email")


def find_by_email(email):
    return db.session.execute(db.select(User).where(func.lower(User.email) == normalise_email(email))).scalar_one_or_none()


# ---------------------------------------------------------------------- registration
def _check_password_rules(password, field="password"):
    minimum = current_app.config["PASSWORD_MIN_LENGTH"]
    if len(password or "") < minimum:
        raise ServiceError(f"The password must have at least {minimum} characters.", field=field)


def _new_user(role, status, full_name, email, password, licence_number=None):
    if not (full_name or "").strip():
        raise ServiceError("Please enter your name.", field="full_name")
    email = check_email(email)
    _check_password_rules(password)
    if find_by_email(email):
        raise ServiceError("An account with this e-mail address already exists.", field="email")
    user = User(role=role, status=status, full_name=full_name.strip(), email=email,
                password_hash=generate_password_hash(password),      # salted scrypt hash (SC-01)
                licence_number=licence_number)
    db.session.add(user)
    db.session.commit()
    return user


def register_patient(full_name, email, password):
    """US-01, A1: a patient account is Active immediately."""
    return _new_user("patient", "active", full_name, email, password)


def register_doctor(full_name, email, password, licence_number):
    """US-12, A2: a doctor account is Pending until the administrator approves it."""
    licence_number = (licence_number or "").strip()
    if not licence_number:
        raise ServiceError("Please enter your medical licence number.", field="licence_number")
    return _new_user("doctor", "pending", full_name, email, password, licence_number)


def create_admin(full_name, email, password):
    """D25: administrators are created only with the server command `flask create-admin`."""
    return _new_user("admin", "active", full_name, email, password)


# ---------------------------------------------------------------------- login throttling (SC-03, D117)
def _setting(name, default):
    """A positive whole number from the settings (NFR-31); anything else gives the default."""
    value = current_app.config.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else default


def throttle_settings():
    """(failures, window minutes, lock minutes): shown on the login page and used by the rule below."""
    return (_setting("LOGIN_MAX_FAILURES", 5), _setting("LOGIN_WINDOW_MINUTES", 15), _setting("LOGIN_LOCK_MINUTES", 15))


def warn_after():
    """From this many wrong passwords on, the login page tells how many attempts are left (D119). Always below
    the limit, so the warning comes before the pause."""
    limit = throttle_settings()[0]
    return max(1, min(_setting("LOGIN_WARN_AFTER", 2), limit - 1))


def _throttle_key(email):
    return hashlib.sha256(normalise_email(email).encode("utf-8")).hexdigest()


def login_locked(email, now=None):
    """True while logging in with this e-mail address is paused. Works for any text: an unknown address
    is throttled exactly like a known one, so the answer reveals nothing about which accounts exist."""
    now = now or utc_now()
    row = db.session.get(LoginThrottle, _throttle_key(email))
    return bool(row and row.locked_until and row.locked_until > now)


def login_state(email, now=None):
    """What the login page needs to tell the person (D119): how many wrong passwords count against this e-mail
    address, how many attempts are left, and whether (and for how long) logging in is paused. It is computed for
    any text in the same way, whether or not an account exists, so it reveals nothing about accounts."""
    now = now or utc_now()
    limit, window_minutes, lock_minutes = throttle_settings()
    state = {"failures": 0, "limit": limit, "attempts_left": limit, "warn": False, "locked": False,
             "seconds_left": 0, "locked_until": None, "lock_minutes": lock_minutes}
    row = db.session.get(LoginThrottle, _throttle_key(email)) if email else None
    if row is None:
        return state
    if row.locked_until and row.locked_until > now:
        state.update(failures=row.failures, attempts_left=0, locked=True, locked_until=row.locked_until,
                     seconds_left=max(1, int((row.locked_until - now).total_seconds() + 0.999)))
        return state
    if row.window_started_at + timedelta(minutes=window_minutes) <= now:
        return state                                            # old failures no longer count
    state.update(failures=row.failures, attempts_left=max(limit - row.failures, 0),
                 warn=row.failures >= warn_after())
    return state


def locked_message():
    return LOCKED_LOGIN_ERROR.format(minutes=throttle_settings()[2])


def _record_failed_login(email, now):
    """Count one failed login: 5 within a window of 15 minutes (counted from the first failure) start a pause of
    15 minutes (D57). The count goes up in one UPDATE, so two requests at the same moment cannot both read 4."""
    limit, window_minutes, lock_minutes = throttle_settings()
    window = timedelta(minutes=window_minutes)
    key = _throttle_key(email)
    # rows whose window and pause are over are removed here, so the table only holds recent failures
    db.session.execute(delete(LoginThrottle).where(
        LoginThrottle.window_started_at <= now - window,
        or_(LoginThrottle.locked_until.is_(None), LoginThrottle.locked_until <= now)))
    for _ in range(2):
        counted = db.session.execute(update(LoginThrottle).where(LoginThrottle.key_hash == key)
                                     .values(failures=LoginThrottle.failures + 1)).rowcount
        if counted:
            break
        try:
            db.session.add(LoginThrottle(key_hash=key, failures=1, window_started_at=now))
            db.session.flush()
            break
        except IntegrityError:                                  # another request created the row a moment ago
            db.session.rollback()
    row = db.session.get(LoginThrottle, key)
    if row is not None:
        db.session.refresh(row)
        if row.failures >= limit and not (row.locked_until and row.locked_until > now):
            row.locked_until = now + timedelta(minutes=lock_minutes)
            current_app.logger.warning("logging in is paused for %s minutes after %s failed attempts for one e-mail "
                                       "address (SC-03)", lock_minutes, row.failures)
    db.session.commit()


def _clear_failed_logins(email):
    db.session.execute(delete(LoginThrottle).where(LoginThrottle.key_hash == _throttle_key(email)))
    db.session.commit()


def unlock_login(email):
    """Server command `flask unlock-login` (D117): for a person who locked themselves out and cannot wait."""
    row = db.session.get(LoginThrottle, _throttle_key(email))
    if row is None:
        return False
    db.session.delete(row)
    db.session.commit()
    return True


# ---------------------------------------------------------------------- login and profile
def _failure_message(email, now):
    """The wrong password that makes the limit is the one that starts the pause, so it gets the pause message."""
    return locked_message() if login_locked(email, now) else GENERIC_LOGIN_ERROR


def authenticate(email, password):
    """US-02. Returns (user, None) on success or (None, message) on failure.

    The status of an account (pending, rejected, deactivated) is revealed only after the
    correct password was entered, so strangers cannot find out which accounts exist.
    """
    now = utc_now()
    if login_locked(email, now):                                # SC-03: no password is tried while paused, not even
        check_password_hash(_DUMMY_HASH, password or "")        # the right one; the same work as for a wrong password
        return None, locked_message()
    user = find_by_email(email)
    if user is None:
        check_password_hash(_DUMMY_HASH, password or "")
        _record_failed_login(email, now)
        return None, _failure_message(email, now)
    if not check_password_hash(user.password_hash, password or ""):
        _record_failed_login(email, now)
        return None, _failure_message(email, now)
    _clear_failed_logins(email)                                 # the right password: the count starts again
    if user.status != "active":
        return None, STATUS_MESSAGES[user.status]
    user.last_login_at = utc_now()
    db.session.commit()
    return user, None


def update_profile(user, full_name):
    """US-03. Only the name can be changed; role and licence number cannot (D19)."""
    if not (full_name or "").strip():
        raise ServiceError("Please enter your name.", field="full_name")
    user.full_name = full_name.strip()
    db.session.commit()


def change_password(user, current_password, new_password):
    """US-03: the new password requires the current one. All other sessions end (D80)."""
    if not check_password_hash(user.password_hash, current_password or ""):
        raise ServiceError("The current password is not correct.", field="current_password")
    _check_password_rules(new_password, field="new_password")
    user.password_hash = generate_password_hash(new_password)
    db.session.commit()


def delete_patient_account(user, password):
    """US-11, A5, UC04 (D41, D115): a patient erases the account and everything that belongs to it (GDPR Art. 17).
    Only patients (doctors are deactivated, never deleted, D24; the administrator is created by command). The
    password is asked again, so a forgotten open session cannot erase a person's data.
    Everything goes in one transaction: the account and, through the database's ON DELETE CASCADE rules, all cases
    in every state with their AI results, doctor reports and e-mail log rows. Audit rows stay, but their user and
    case are emptied (SET NULL): they hold no personal or medical content (D48). The files (X-rays, heat-maps, PDF
    reports) are removed only after the commit, so a failed commit never loses data; a file that cannot be removed
    is logged. Returns the number of cases that were erased."""
    if user.role != "patient":
        raise ServiceError("Only patient accounts can be deleted here. Doctor accounts are deactivated by the "
                           "administrator.")
    if not check_password_hash(user.password_hash, password or ""):
        raise ServiceError("The password is not correct.", field="password")
    user_id = user.id
    uploads = [n for n in db.session.execute(
        db.select(XrayCase.image_filename).where(XrayCase.patient_id == user_id)).scalars() if n]
    uploads += [n for n in db.session.execute(
        db.select(Prediction.heatmap_filename).join(XrayCase, Prediction.case_id == XrayCase.id)
        .where(XrayCase.patient_id == user_id)).scalars() if n]
    reports = [n for n in db.session.execute(
        db.select(Report.pdf_filename).join(XrayCase, Report.case_id == XrayCase.id)
        .where(XrayCase.patient_id == user_id)).scalars() if n]
    n_cases = db.session.execute(db.select(func.count()).select_from(XrayCase)
                                 .where(XrayCase.patient_id == user_id)).scalar()
    db.session.execute(delete(User).where(User.id == user_id, User.role == "patient"))
    db.session.commit()
    db.session.expire_all()
    for folder, names in ((current_app.config["UPLOAD_FOLDER"], uploads), (current_app.config["REPORT_FOLDER"], reports)):
        for name in names:
            try:
                (folder / name).unlink(missing_ok=True)
            except OSError:
                current_app.logger.warning("file %s of a deleted account could not be removed", name)
    current_app.logger.info("a patient account was deleted with %s case(s) and %s file(s)", n_cases,
                            len(uploads) + len(reports))
    return n_cases


def set_password(email, new_password):
    """Server command `flask set-password` (D81): last resort if e-mail is not available."""
    user = find_by_email(email)
    if user is None:
        raise ServiceError("No account with this e-mail address exists.", field="email")
    _check_password_rules(new_password)
    user.password_hash = generate_password_hash(new_password)
    db.session.commit()
    _clear_failed_logins(user.email)                            # the operator reset the password: no pause either
    return user


# ---------------------------------------------------------------------- password reset (US-28, SC-20)
def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="medscan-password-reset")


def make_reset_token(user):
    """Signed with the secret key, so it cannot be forged. It contains the password fingerprint,
    so it stops working as soon as the password has been changed: the link works only once."""
    return _serializer().dumps({"u": user.id, "f": user.password_fingerprint})


# Only accounts that can (or soon can) log in get a reset e-mail. A deactivated or rejected account
# sees the same message on screen but receives nothing, because a new password would not help it (D84).
RESETTABLE = ("active", "pending")


def user_for_reset_token(token):
    """The user of a valid token, or None if the link is forged, expired or already used,
    or if the account can no longer log in (deactivated or rejected after the link was sent, D84)."""
    try:
        data = _serializer().loads(token, max_age=current_app.config["PASSWORD_RESET_MINUTES"] * 60)
    except (BadSignature, SignatureExpired):
        return None
    user = db.session.get(User, data.get("u")) if isinstance(data, dict) else None
    if user is None or user.password_fingerprint != data.get("f") or user.status not in RESETTABLE:
        return None
    return user


def request_password_reset(email):
    """US-28. Always behaves the same for the caller, whether or not the e-mail is registered,
    so the reset page cannot be used to find out who has an account. Sends at most one e-mail per
    account every few minutes, so nobody can flood someone's inbox."""
    user = find_by_email(email)
    if user is None or user.status not in RESETTABLE:
        return
    previous = notification_service.last_sent(user, "password_reset")
    wait = current_app.config["PASSWORD_RESET_RESEND_MINUTES"] * 60
    if previous and (utc_now() - previous).total_seconds() < wait:
        return
    link = notification_service.link("auth.reset_password", token=make_reset_token(user))
    notification_service.password_reset(user, link, current_app.config["PASSWORD_RESET_MINUTES"])


def reset_password(token, new_password):
    """US-28: set the new password. The link then stops working and all sessions end (D80)."""
    user = user_for_reset_token(token)
    if user is None:
        raise ServiceError("This link is invalid, has expired or has already been used. Please request a new one.")
    _check_password_rules(new_password)
    user.password_hash = generate_password_hash(new_password)
    db.session.commit()
    _clear_failed_logins(user.email)                            # whoever controls the mailbox may log in again at once
    return user


# ---------------------------------------------------------------------- administrator (US-23, US-24)
def search_users(query=None, role=None, status=None):
    stmt = db.select(User).order_by(User.created_at.desc())
    if query:
        like = f"%{query.strip()}%"
        stmt = stmt.where(or_(User.full_name.ilike(like), User.email.ilike(like)))
    if role in User.ROLES:
        stmt = stmt.where(User.role == role)
    if status in User.STATUSES:
        stmt = stmt.where(User.status == status)
    return db.session.execute(stmt).scalars().all()


def pending_doctors():
    return db.session.execute(db.select(User).where(User.role == "doctor", User.status == "pending")
                              .order_by(User.created_at)).scalars().all()


def _get_user(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        raise ServiceError("This account does not exist.")
    return user


def decide_doctor(admin, doctor_id, approve, notify=True):
    """US-23, D2: Pending -> Active (approve) or Rejected (reject); who and when are stored.
    The doctor gets e-mail E3 (approved) or E4 (rejected) (step 5.4). notify=False is for `flask seed-demo`,
    which must not send e-mails to made-up addresses.
    Returns (doctor, e-mail status): "sent", "failed" or None (no e-mail was tried)."""
    doctor = _get_user(doctor_id)
    if doctor.role != "doctor" or doctor.status != "pending":
        raise ServiceError("Only pending doctor registrations can be approved or rejected.")
    doctor.status = "active" if approve else "rejected"
    doctor.approved_at = utc_now()
    doctor.approved_by_id = admin.id
    audit_service.record(admin.id, "user_approved" if approve else "user_rejected", target_user_id=doctor.id)   # D124
    db.session.commit()
    mail_status = None
    if notify:                                          # after the commit: a mail problem never undoes the decision
        mail_status = (notification_service.doctor_approved if approve else notification_service.doctor_rejected)(doctor)
    return doctor, mail_status


def set_active(admin, user_id, active, notify=True):
    """US-24, D3: deactivate or reactivate an account; data is kept.
    An administrator cannot deactivate their own account (Table 3.2, footnote 4).
    Deactivating a doctor returns the cases assigned to them to the queue, in the same transaction (D40).
    The person gets e-mail E6 (deactivated) or E7 (active again), D111; notify=False is for `flask seed-demo`.
    Returns (user, number of released cases, e-mail status "sent" / "failed" / None)."""
    from . import case_service                      # here, to avoid a circular import
    user = _get_user(user_id)
    if user.id == admin.id:
        raise ServiceError("You cannot deactivate your own account.")
    if active and user.status != "deactivated":
        raise ServiceError("Only deactivated accounts can be reactivated.")
    if not active and user.status != "active":
        raise ServiceError("Only active accounts can be deactivated.")
    user.status = "active" if active else "deactivated"
    released = case_service.release_cases_of(user, by_user=admin) if (not active and user.role == "doctor") else 0
    audit_service.record(admin.id, "user_reactivated" if active else "user_deactivated", target_user_id=user.id)   # D124
    db.session.commit()
    mail_status = None
    if notify:                                          # after the commit: a mail problem never undoes the change
        mail_status = (notification_service.account_reactivated if active else notification_service.account_deactivated)(user)
    return user, released, mail_status
