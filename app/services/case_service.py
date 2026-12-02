"""
case_service: the ONLY code that creates cases or changes their status (thesis Section 4.1).

Phase 3: upload (T1), listing, ownership checks, protected image files.
Phase 4: the AI step (T2/T3) with the urgency rule (Table 3.4), the doctor's review (T4, T5, T8),
release (T6/T7) and the administrator's technical case list. Phase 5 adds cancel (T9/T10) and the
Grad-CAM heat-map stored with the prediction (step 5.1).

Every status change that a person starts is a *conditional update*: the database changes the row only
if it is still in the expected state (and, for submit/release, still assigned to that doctor). Two
doctors pressing "Start review" at the same moment therefore can never both get the case (D49).
"""
import io
import math
import statistics as stats_lib
import uuid
import warnings
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import abort, current_app
from PIL import Image, UnidentifiedImageError
from sqlalchemy import case as sql_case
from sqlalchemy import delete, func, select, update

from ..extensions import db
from ..models import CLASSES, Prediction, Report, User, XrayCase, utc_now
from . import ServiceError, audit_service, notification_service, report_service
from .ai_service import AIUnavailable, ai

WAITING = ("ai_screened", "ai_failed")                 # the composite state "Waiting for review" (Figure 4.2)
ACUTE = ("COVID-19", "Bacterial Pneumonia", "Viral Pneumonia")
URGENCY_ORDER = {"high": 0, "medium": 1, "low": 2}
NOTES_MAX = 2000

ALLOWED_FORMATS = {"PNG": ("image/png", ".png"), "JPEG": ("image/jpeg", ".jpg")}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def validate_image(data):
    """SC-08: the file must really be a PNG or JPEG image (checked by content, not by the file
    name), at most 10 MB, and not a 'decompression bomb' (a tiny file that expands to a huge
    image in memory). Returns (mime type, file extension)."""
    if not data:
        raise ServiceError("Please choose an image file.", field="xray")
    if len(data) > current_app.config["MAX_UPLOAD_BYTES"]:
        raise ServiceError(f"The file is larger than {current_app.config['MAX_UPLOAD_BYTES'] // (1024 * 1024)} MB.", field="xray")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as img:
                fmt = img.format
                img.verify()                                   # detects truncated or broken files
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise ServiceError("The file is not a valid PNG or JPEG image.", field="xray")
    if fmt not in ALLOWED_FORMATS:
        raise ServiceError("Only PNG and JPEG images are accepted.", field="xray")
    return ALLOWED_FORMATS[fmt]


def create_case(patient, file_storage, consent, notify=True):
    """T1, US-04: save the X-ray under a random name and create the case (status Submitted).
    notify=False: no e-mail is sent for this case (used only by `flask seed-demo`, D121)."""
    if not consent:
        raise ServiceError("Please tick the box to confirm your consent.", field="consent")   # D52
    data = file_storage.read() if file_storage else b""
    mime, ext = validate_image(data)
    filename = f"{uuid.uuid4().hex}{ext}"                     # random name, original name never used
    path = current_app.config["UPLOAD_FOLDER"] / filename
    path.write_bytes(data)
    try:
        case = XrayCase(patient_id=patient.id, status="submitted", image_filename=filename,
                        image_mime=mime, image_size_bytes=len(data))
        db.session.add(case)
        db.session.commit()
    except Exception:
        db.session.rollback()
        path.unlink(missing_ok=True)                           # no orphan file if saving the case failed
        raise
    current_app.logger.info("case %s created (T1)", case.id)  # no personal or medical data in logs
    screen_case(case.id, notify=notify)                        # UC05 step 6: UC06 at once (D36)
    return db.session.get(XrayCase, case.id)


# ------------------------------------------------------------------------------------- AI step (UC06)
def percent(p):
    """Confidence as a whole percentage, rounded DOWN, so that a value shown as "70 %" is really
    >= 0.70 and never sits on the other side of the urgency threshold than it looks (D89)."""
    return math.floor(round(p * 100, 6))


def urgency_for(predicted_class, confidence, threshold):
    """Table 3.4. Returns (urgency, reason shown to doctors next to the badge, US-14)."""
    pct = percent(confidence)
    if predicted_class in ACUTE and confidence >= threshold:
        return "high", f"{predicted_class} suspected ({pct} %)"
    if predicted_class == "Emphysema":
        return "medium", f"Emphysema suspected ({pct} %)"
    if predicted_class == "Normal" and confidence >= threshold:
        return "low", f"Normal ({pct} %)"
    return "medium", f"Uncertain: {predicted_class} ({pct} %)"     # an uncertain result is never "normal"


def _valid_result(r):
    probs = r.get("probabilities") or {}
    ok = (r.get("predicted_class") in CLASSES and 0.0 <= float(r.get("confidence", -1)) <= 1.0
          and set(probs) == set(CLASSES) and all(0.0 <= float(v) <= 1.0 for v in probs.values()))
    if not ok:
        raise AIUnavailable("the model returned an invalid result")


def _save_heatmap(case_id, png):
    """Step 5.1 (US-17, D100): store the Grad-CAM picture next to the X-ray under its own random name.
    The heat-map is optional (UC06 alternative flow 2a): no picture, a picture that is not a PNG, or a file
    that cannot be written all give None, and the prediction is stored without a heat-map."""
    if not png:
        return None
    if not png.startswith(PNG_SIGNATURE):
        current_app.logger.warning("case %s: the heat-map is not a PNG picture and was dropped", case_id)
        return None
    filename = f"{uuid.uuid4().hex}.png"
    try:
        (current_app.config["UPLOAD_FOLDER"] / filename).write_bytes(png)
    except OSError:
        current_app.logger.warning("case %s: the heat-map file could not be written", case_id)
        return None
    return filename


def _delete_upload_file(filename):
    if filename:
        try:
            (current_app.config["UPLOAD_FOLDER"] / filename).unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("file %s could not be deleted", filename)


def screen_case(case_id, notify=True):
    """T2 (prediction stored, urgency from Table 3.4) or T3 (AI Failed, urgency Medium).
    Only for a case that is still *Submitted*; never raises, so an upload always succeeds (NFR-15).
    notify=False: the High-urgency alert E2 is not sent (demo data, D121)."""
    case = db.session.get(XrayCase, case_id)
    if case is None or case.status != "submitted":
        return case
    heatmap = None
    try:
        result = ai().predict(str(image_path(case)))
        _valid_result(result)
        urgency, reason = urgency_for(result["predicted_class"], result["confidence"],
                                      current_app.config["URGENCY_THRESHOLD"])
        heatmap = _save_heatmap(case.id, result.get("heatmap_png"))      # written before the commit (D77): if
        db.session.add(Prediction(                                       # the commit fails, it is deleted again
            case_id=case.id, predicted_class=result["predicted_class"], confidence=float(result["confidence"]),
            probabilities={c: float(result["probabilities"][c]) for c in CLASSES}, heatmap_filename=heatmap,
            model_name=str(result["model_name"]), model_version=str(result["model_version"]),
            inference_ms=float(result["inference_ms"])))
        case.status, case.urgency, case.urgency_reason, case.screened_at = "ai_screened", urgency, reason, utc_now()
        db.session.commit()
        current_app.logger.info("case %s screened (T2), %.0f ms%s", case.id, result["inference_ms"],
                                "" if heatmap else ", no heat-map")
        if urgency == "high" and notify:
            alert_doctors(case.id)                                       # E2 (US-20); never raises
    except Exception as e:
        db.session.rollback()
        _delete_upload_file(heatmap)                                     # no orphan file if saving failed
        error = str(e) if isinstance(e, AIUnavailable) else f"result could not be stored ({type(e).__name__})"
        case = db.session.get(XrayCase, case_id)
        if case is None:                                                 # the patient deleted the account meanwhile
            current_app.logger.warning("case %s was deleted while the AI step was running (D115)", case_id)
            return None
        case.status, case.urgency, case.urgency_reason = "ai_failed", "medium", "AI not available"
        case.ai_error, case.screened_at = error[:300], utc_now()
        db.session.commit()
        current_app.logger.warning("case %s: AI pre-screening failed (T3): %s", case.id, error)
    return case


def alert_doctors(case_id):
    """E2 (US-20, D29, D112): a case with urgency High is announced to every active doctor, once per case.
    The claim is a conditional update on `high_alert_sent_at` (as in D49), so a second call, for example from
    `flask ai-retry`, or two servers at the same moment cannot send the alert twice. Never raises: the case has
    been screened and an alert problem must not undo that (NFR-16)."""
    try:
        claimed = db.session.execute(
            update(XrayCase).where(XrayCase.id == case_id, XrayCase.urgency == "high",
                                   XrayCase.high_alert_sent_at.is_(None))
            .values(high_alert_sent_at=utc_now()).execution_options(synchronize_session=False))
        db.session.commit()
        if claimed.rowcount != 1:
            return
        doctor_ids = db.session.execute(select(User.id).where(User.role == "doctor", User.status == "active")
                                        .order_by(User.id)).scalars().all()
        if doctor_ids:
            notification_service.high_urgency_alert(case_id, doctor_ids)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("high-urgency alert for case %s could not be started", case_id)


def stuck_cases(older_than_minutes=2):
    """Cases still *Submitted* although the AI step should have finished (e.g. the server stopped
    during the prediction). `flask ai-retry` screens them again, so no case is lost (D36)."""
    limit = utc_now().timestamp() - older_than_minutes * 60
    rows = db.session.execute(select(XrayCase).where(XrayCase.status == "submitted")).scalars().all()
    return [c for c in rows if c.submitted_at.timestamp() <= limit]


def cases_of_patient(patient):
    """US-05: only the patient's own cases, newest first."""
    return db.session.execute(db.select(XrayCase).where(XrayCase.patient_id == patient.id)
                              .order_by(XrayCase.submitted_at.desc(), XrayCase.id.desc())).scalars().all()


def case_for_patient(patient, case_id):
    """Object-level check (SC-05): a patient may open only their own case.
    Someone else's case answers 404, exactly like a case that does not exist (Section 3.3)."""
    case = db.session.get(XrayCase, case_id)
    if case is None or case.patient_id != patient.id:
        abort(404)
    return case


def cancel_case(patient, case_id):
    """T9/T10, US-10: the patient withdraws a case while it is still waiting for review (for example an image
    uploaded twice by mistake). Like *Start review*, this is a conditional update (D49): if a doctor started the
    review a moment earlier, nothing changes and the patient is told why. Afterwards the case keeps only its
    number, owner and timestamps (D37): the image, the AI result and the urgency are removed (D98)."""
    case = case_for_patient(patient, case_id)                     # someone else's case -> 404 (SC-05)
    image = case.image_filename
    heatmap = case.prediction.heatmap_filename if case.prediction else None
    result = db.session.execute(
        update(XrayCase)
        .where(XrayCase.id == case_id, XrayCase.patient_id == patient.id,
               XrayCase.status.in_(WAITING), XrayCase.assigned_doctor_id.is_(None))
        .values(status="cancelled", cancelled_at=utc_now(), image_filename=None, image_mime=None,
                image_size_bytes=None, urgency=None, urgency_reason=None, ai_error=None)
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        db.session.rollback()
        db.session.expire_all()
        case = case_for_patient(patient, case_id)
        if case.status == "under_review":
            raise ServiceError(f"A doctor has already started reviewing case #{case.id}, so it can no longer be cancelled.")
        if case.status == "completed":
            raise ServiceError(f"Case #{case.id} already has a result and can no longer be cancelled.")
        if case.status == "cancelled":
            raise ServiceError(f"Case #{case.id} was already cancelled.")
        raise ServiceError(f"Case #{case.id} is still being checked. Please try again in a moment.")
    db.session.execute(delete(Prediction).where(Prediction.case_id == case_id))
    audit_service.record(patient.id, "case_cancelled", case_id)
    db.session.commit()
    db.session.expire_all()
    # files are removed only after the database change is saved, so a failed commit never loses an image
    for name in (image, heatmap):
        _delete_upload_file(name)
    current_app.logger.info("case %s cancelled by the patient (T9/T10)", case_id)
    return case_for_patient(patient, case_id)


def image_path(case):
    """Path of the stored X-ray. The file name comes from the database, never from the request (SC-06)."""
    if not case.image_filename:
        abort(404)
    path = current_app.config["UPLOAD_FOLDER"] / case.image_filename
    if not path.is_file():
        abort(404)
    return path


def heatmap_path(case):
    """Path of the stored Grad-CAM picture (C6). Like the X-ray, the file name comes from the database (SC-06);
    a case without prediction or without heat-map answers 404."""
    prediction = case.prediction
    if prediction is None or not prediction.heatmap_filename:
        abort(404)
    path = current_app.config["UPLOAD_FOLDER"] / prediction.heatmap_filename
    if not path.is_file():
        abort(404)
    return path


# ------------------------------------------------------------------------------------- doctors (P10-P12)
def _urgency_rank():
    return sql_case(*[(XrayCase.urgency == u, r) for u, r in URGENCY_ORDER.items()], else_=3)


def review_queue(show="all"):
    """P10, US-13: waiting and in-review cases; High -> Medium -> Low, then the oldest first.
    show: "all", "waiting" or "review"."""
    statuses = {"waiting": WAITING, "review": ("under_review",)}.get(show, WAITING + ("under_review",))
    return db.session.execute(select(XrayCase).where(XrayCase.status.in_(statuses))
                              .order_by(_urgency_rank(), XrayCase.submitted_at, XrayCase.id)).scalars().all()


def queue_counts():
    rows = db.session.execute(select(XrayCase.status, db.func.count()).where(
        XrayCase.status.in_(WAITING + ("under_review",))).group_by(XrayCase.status)).all()
    counts = dict(rows)
    return {"waiting": sum(counts.get(s, 0) for s in WAITING), "review": counts.get("under_review", 0)}


def overdue_hours():
    """US-21: the limit is a setting (OVERDUE_HOURS, NFR-31). A value that is not a positive number would mark
    every case (0) or none (negative) and is replaced by the default of 24 hours."""
    value = current_app.config.get("OVERDUE_HOURS")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return int(value) if value == int(value) else value
    return 24


def is_overdue(case, now=None):
    """US-21, D116: a case is overdue when it is not finished (not completed, not cancelled) and was uploaded
    OVERDUE_HOURS or more ago. It is computed from the upload time and never stored (D38, D47), so changing
    the setting changes every case at once. `now` (UTC, naive) exists for the tests."""
    now = now or utc_now()
    return (case.status in OPEN_STATES and case.submitted_at is not None
            and now - case.submitted_at >= timedelta(hours=overdue_hours()))


def overdue_count(now=None, statuses=None):
    """How many unfinished cases are overdue: the same rule as `is_overdue`, as one database count.
    `statuses`: only these states (the doctor's queue), default every unfinished state."""
    now = now or utc_now()
    return db.session.scalar(select(func.count()).select_from(XrayCase).where(
        XrayCase.status.in_(statuses or OPEN_STATES),
        XrayCase.submitted_at <= now - timedelta(hours=overdue_hours())))


def completed_cases():
    """P11: completed cases, newest result first (view only)."""
    return db.session.execute(select(XrayCase).where(XrayCase.status == "completed")
                              .order_by(XrayCase.completed_at.desc(), XrayCase.id.desc())).scalars().all()


def case_for_doctor(case_id):
    """Doctors may VIEW every case (Table 3.2, C3-C6). A case that does not exist answers 404."""
    case = db.session.get(XrayCase, case_id)
    if case is None:
        abort(404)
    return case


def _refuse(case_id, wanted):
    """Explain why a conditional update changed nothing."""
    db.session.rollback()
    case = case_for_doctor(case_id)
    if case.status == "under_review" and wanted == "start":
        raise ServiceError(f"Case #{case.id} is already under review by Dr {case.assigned_doctor.full_name}.")
    if case.status == "completed":
        raise ServiceError(f"Case #{case.id} is already completed. A completed review cannot be changed.")
    if case.status == "under_review":
        raise ServiceError(f"Case #{case.id} is assigned to Dr {case.assigned_doctor.full_name}. "
                           "Only that doctor can submit or release it.")
    if case.status == "cancelled":
        raise ServiceError(f"Case #{case.id} was cancelled by the patient.")
    if case.status == "submitted":
        raise ServiceError(f"Case #{case.id} is still being pre-screened. Please try again in a moment.")
    raise ServiceError(f"Case #{case.id} is not under review.")


def start_review(doctor, case_id):
    """T4/T5, US-15: assign a waiting case to this doctor - only if it is still free (D49)."""
    result = db.session.execute(
        update(XrayCase)
        .where(XrayCase.id == case_id, XrayCase.status.in_(WAITING), XrayCase.assigned_doctor_id.is_(None))
        .values(status="under_review", assigned_doctor_id=doctor.id, review_started_at=utc_now())
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        _refuse(case_id, "start")
    audit_service.record(doctor.id, "review_started", case_id)
    db.session.commit()
    return case_for_doctor(case_id)


def release(user, case_id, by_admin=False):
    """T6/T7, US-19 / US-25: back to the queue, into the waiting state it came from
    (AI Screened if a prediction exists, otherwise AI Failed)."""
    case = case_for_doctor(case_id)
    if case.status != "under_review":
        _refuse(case_id, "release")
    if not by_admin and case.assigned_doctor_id != user.id:
        _refuse(case_id, "release")
    target = "ai_screened" if case.prediction is not None else "ai_failed"
    result = db.session.execute(
        update(XrayCase)
        .where(XrayCase.id == case_id, XrayCase.status == "under_review",
               XrayCase.assigned_doctor_id == case.assigned_doctor_id)
        .values(status=target, assigned_doctor_id=None, review_started_at=None)
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        _refuse(case_id, "release")
    audit_service.record(user.id, "case_released", case_id)
    db.session.commit()
    db.session.expire_all()
    return case_for_doctor(case_id)


def release_cases_of(doctor, by_user):
    """D40: when a doctor is deactivated, the cases assigned to them return to the queue.
    Runs inside the caller's transaction (no commit here). Returns the number of cases released."""
    ids = db.session.execute(select(XrayCase.id).where(XrayCase.status == "under_review",
                                                       XrayCase.assigned_doctor_id == doctor.id)).scalars().all()
    if not ids:
        return 0
    has_prediction = XrayCase.id.in_(select(Prediction.case_id))
    for target, condition in (("ai_screened", has_prediction), ("ai_failed", ~has_prediction)):
        db.session.execute(update(XrayCase).where(XrayCase.id.in_(ids), condition)
                           .values(status=target, assigned_doctor_id=None, review_started_at=None)
                           .execution_options(synchronize_session=False))
    for case_id in ids:
        audit_service.record(by_user.id, "case_released", case_id)
    return len(ids)


def submit_review(doctor, case_id, final_class, notes, notify=True):
    """T8, US-18: the assigned doctor's final result. The class must be chosen actively (D39);
    "Other" needs notes (D44). Afterwards the review cannot be changed (R5).
    notify=False: the patient is not e-mailed (E1); used only by `flask seed-demo`, D121."""
    if final_class not in Report.FINAL_CLASSES:
        raise ServiceError("Please select the final diagnosis.", field="final_class")
    notes = (notes or "").strip() or None
    if final_class == "Other" and not notes:
        raise ServiceError("Please describe the finding in the notes.", field="notes")
    if notes and len(notes) > NOTES_MAX:
        raise ServiceError(f"The notes may be at most {NOTES_MAX} characters long.", field="notes")
    result = db.session.execute(
        update(XrayCase)
        .where(XrayCase.id == case_id, XrayCase.status == "under_review", XrayCase.assigned_doctor_id == doctor.id)
        .values(status="completed", completed_at=utc_now())
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        _refuse(case_id, "submit")
    prediction = db.session.execute(select(Prediction).where(Prediction.case_id == case_id)).scalar_one_or_none()
    agrees = None if prediction is None else (final_class == prediction.predicted_class)   # empty if AI failed
    db.session.add(Report(case_id=case_id, doctor_id=doctor.id, final_class=final_class, notes=notes,
                          agrees_with_ai=agrees))
    audit_service.record(doctor.id, "review_submitted", case_id)
    db.session.commit()
    report_id = db.session.execute(select(Report.id).where(Report.case_id == case_id)).scalar_one()
    report_service.try_store_pdf(report_id)       # US-08: never blocks the review (UC12 6a); made later if it fails
    done = db.session.get(XrayCase, case_id)
    if notify:
        notification_service.result_ready(db.session.get(User, done.patient_id), done)   # E1, US-09: never blocks either
    db.session.expire_all()
    current_app.logger.info("case %s completed (T8)", case_id)
    return case_for_doctor(case_id)


# ------------------------------------------------------------------------------------- administrator (P15)
ADMIN_LABEL = {"submitted": "Submitted (AI step not finished)", "ai_screened": "Waiting for review",
               "ai_failed": "Waiting for review (AI not available)", "under_review": "Under review",
               "completed": "Completed", "cancelled": "Cancelled"}


def admin_cases(show="open"):
    """P15, US-25 (D7, D21): technical list only - number, status, assigned doctor, times.
    No patient identity, image, AI output, urgency or diagnosis. show: "open" or "all"."""
    stmt = select(XrayCase)
    if show != "all":
        stmt = stmt.where(XrayCase.status.in_(("submitted",) + WAITING + ("under_review",)))
    return db.session.execute(stmt.order_by(XrayCase.submitted_at, XrayCase.id)).scalars().all()


# ------------------------------------------------------------------------------ statistics (step 5.5)
OPEN_STATES = ("submitted",) + WAITING + ("under_review",)


def stats_days(value):
    """The period of the 'cases per day' chart: one of the configured choices, otherwise the default.
    A wrong value in the address is not an error page; it simply gives the default (US-26)."""
    choices = current_app.config["STATS_DAYS_CHOICES"]
    try:
        days = int(value)
    except (TypeError, ValueError):
        return current_app.config["STATS_DEFAULT_DAYS"]
    return days if days in choices else current_app.config["STATS_DEFAULT_DAYS"]


def statistics(days=None, now=None):
    """P16, US-26 (D21, D47): aggregated numbers for the administrator. Everything is computed from the
    stored timestamps and states when the page is opened; nothing is stored extra, and nothing is
    returned that belongs to one case: no patient, image, AI class, diagnosis or notes.
    The AI class is deliberately not counted either: in a small clinic 'one COVID-19 case' is
    almost an individual health fact (D114). `now` (UTC, naive) exists for the tests."""
    days = stats_days(days)
    now = now or utc_now()
    tz = ZoneInfo(current_app.config["DISPLAY_TIMEZONE"])

    by_status = dict(db.session.execute(select(XrayCase.status, func.count()).group_by(XrayCase.status)).all())
    waiting = sum(by_status.get(s, 0) for s in WAITING)
    status_rows = [("Waiting for review", waiting), ("Under review", by_status.get("under_review", 0)),
                   ("Completed", by_status.get("completed", 0)), ("Cancelled", by_status.get("cancelled", 0))]
    if by_status.get("submitted", 0):                           # a transient state: shown only when it exists
        status_rows.insert(0, ("Submitted (AI step not finished)", by_status["submitted"]))
    total = sum(by_status.values())
    open_now = sum(by_status.get(s, 0) for s in OPEN_STATES)

    by_urgency = dict(db.session.execute(select(XrayCase.urgency, func.count())
                                         .where(XrayCase.status.in_(OPEN_STATES), XrayCase.urgency.is_not(None))
                                         .group_by(XrayCase.urgency)).all())
    urgency_rows = [(u.capitalize(), by_urgency.get(u, 0)) for u in ("high", "medium", "low")]

    done = db.session.execute(select(XrayCase.submitted_at, XrayCase.completed_at)
                              .where(XrayCase.status == "completed")).all()
    seconds = [max(0.0, (c - s).total_seconds()) for s, c in done]
    turnaround = {"n": len(seconds),
                  "mean": (sum(seconds) / len(seconds)) if seconds else None,
                  "median": stats_lib.median(seconds) if seconds else None}

    # two plain counts: SUM over a Boolean column is converted back to a Boolean by SQLAlchemy (2 would become 1)
    n_ai = db.session.scalar(select(func.count()).select_from(Report).where(Report.agrees_with_ai.is_not(None)))
    n_agree = db.session.scalar(select(func.count()).select_from(Report).where(Report.agrees_with_ai.is_(True)))
    agreement = {"n": n_ai, "agree": int(n_agree),
                 "percent": math.floor(100 * n_agree / n_ai) if n_ai else None}   # rounded down, like D89

    today = now.replace(tzinfo=timezone.utc).astimezone(tz).date()
    first_day = today - timedelta(days=days - 1)
    start_utc = datetime.combine(first_day, time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    counts = {first_day + timedelta(days=i): 0 for i in range(days)}
    for (submitted,) in db.session.execute(select(XrayCase.submitted_at).where(XrayCase.submitted_at >= start_utc)):
        day = submitted.replace(tzinfo=timezone.utc).astimezone(tz).date()
        if day in counts:
            counts[day] += 1
    per_day = [(d.strftime("%d %b").lstrip("0"), n) for d, n in counts.items()]

    return {"days": days, "total": total, "open": open_now, "overdue": overdue_count(now),
            "overdue_hours": overdue_hours(), "by_status": status_rows, "by_urgency": urgency_rows,
            "turnaround": turnaround, "agreement": agreement, "per_day": per_day}
