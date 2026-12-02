"""Sample cases for the demonstration (`flask seed-demo`, plan step 7.1, D121).

The cases are made with the same service functions as the website (upload, AI step, start review, submit
review, cancel), so every rule, constraint and file layout is the real one. Only two things are special:

* **No e-mail is sent** (the demo addresses are made up): the services are called with notify=False.
* **The times are moved into the past** afterwards, so that the demonstration shows what a clinic looks like
  after a few days: an overdue case, a queue with different waiting times, turnaround times in the statistics.
  The interval between the steps of one case (wait, review) is set by the scenario, not by the clock.

The X-ray images come from `ml/data/demo_images/` (made by `python -m ml.select_demo_images` from the held-out
test split, D96). They stay on the author's computer and are never uploaded to Git. The urgency each image must
show is in `demo_images.csv`; the command compares it with what the AI really answered.
"""
import csv
import logging
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from flask import current_app
from sqlalchemy import select, update

from ..extensions import db
from ..models import AuditLog, Prediction, Report, XrayCase, utc_now
from . import ServiceError, account_service, ai_service, case_service, report_service

log = logging.getLogger(__name__)

IMAGES_CSV = "demo_images.csv"


@dataclass(frozen=True)
class Scenario:
    """One sample case. `kind`: waiting | review | confirm | correct | cancel.
    hours_ago = age of the upload; wait_min = time until a doctor started; review_min = time to sign."""
    group: str            # group in demo_images.csv
    index: int            # 0 = first image of the group, 1 = second
    patient: str
    kind: str
    hours_ago: float
    doctor: str = ""
    wait_min: int = 0
    review_min: int = 8
    story: str = ""       # what the case shows in the demonstration


PATIENTS = ("ruta@medscan-test.lt", "jonas@medscan-test.lt", "milda@medscan-test.lt")

# 14 cases for the 14 X-rays of the test data plan (Section 6.x). Oldest first = lowest case number.
SCENARIOS = (
    Scenario("misclassified", 0, "ruta@medscan-test.lt", "correct", 75, "tomas@medscan-test.lt", 150, 14,
             "completed; the doctor corrects the AI (disagreement counted in the statistics)"),
    Scenario("high_viral", 1, "milda@medscan-test.lt", "confirm", 52, "laura@medscan-test.lt", 180, 9,
             "completed; the doctor confirms the AI; PDF report"),
    Scenario("high_viral", 0, "jonas@medscan-test.lt", "waiting", 30, "", 0, 0,
             "High urgency and OVERDUE (30 h)"),
    Scenario("medium_emphysema", 1, "jonas@medscan-test.lt", "confirm", 28, "tomas@medscan-test.lt", 120, 7,
             "completed; Medium urgency case with a result"),
    Scenario("medium_uncertain", 1, "milda@medscan-test.lt", "waiting", 26, "", 0, 0,
             "Medium (uncertain) and OVERDUE (26 h)"),
    Scenario("low_normal", 1, "ruta@medscan-test.lt", "cancel", 20, "", 0, 0,
             "cancelled by the patient (image and AI result removed)"),
    Scenario("low_normal", 0, "milda@medscan-test.lt", "waiting", 12, "", 0, 0,
             "Low urgency, at the bottom of the queue"),
    Scenario("medium_emphysema", 0, "ruta@medscan-test.lt", "waiting", 9, "", 0, 0,
             "Medium urgency"),
    Scenario("high_bacterial", 1, "ruta@medscan-test.lt", "review", 7, "tomas@medscan-test.lt", 40, 0,
             "under review by Dr Tomas (a colleague sees it view-only)"),
    Scenario("high_bacterial", 0, "milda@medscan-test.lt", "waiting", 5, "", 0, 0,
             "High urgency"),
    Scenario("medium_uncertain", 0, "jonas@medscan-test.lt", "waiting", 3.5, "", 0, 0,
             "Medium (uncertain: confidence below 70 %)"),
    Scenario("high_covid", 1, "jonas@medscan-test.lt", "waiting", 2.5, "", 0, 0,
             "High urgency"),
    Scenario("misclassified", 1, "milda@medscan-test.lt", "waiting", 1.5, "", 0, 0,
             "a missed pneumonia: the AI may say Normal / Low, the doctor must still review it"),
    Scenario("high_covid", 0, "ruta@medscan-test.lt", "waiting", 0.4, "", 0, 0,
             "High urgency, the newest case"),
)


@dataclass
class SeedReport:
    """What happened, for the command to print. `rows`: one dict per scenario."""
    rows: list = field(default_factory=list)
    skipped_reason: str = ""          # whole step skipped (no images, cases already there)
    created: int = 0
    ai_failed: int = 0
    urgency_differs: int = 0


def read_images(folder):
    """{(group, n): row} from demo_images.csv; n counts the images of a group from 0. Invalid files are left out."""
    csv_path = Path(folder) / IMAGES_CSV
    if not csv_path.is_file():
        return None
    groups, found = {}, {}
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("group") in (None, "", "invalid") or not row.get("file"):
                continue
            n = groups.get(row["group"], 0)
            groups[row["group"]] = n + 1
            found[(row["group"], n)] = row
    return found


def _active(email, role):
    user = account_service.find_by_email(email)
    return user if user is not None and user.role == role and user.status == "active" else None


def _set_times(case, scenario, now):
    """Move the case into the past: submitted `hours_ago` hours ago, screened a minute later, then the steps the
    scenario implies. Prediction, report and audit lines follow, so nothing is dated before the upload."""
    submitted = now - timedelta(hours=scenario.hours_ago)
    screened = submitted + timedelta(minutes=1)
    values = {"submitted_at": submitted, "screened_at": screened}
    started = completed = cancelled = None
    if scenario.kind in ("review", "confirm", "correct"):
        started = submitted + timedelta(minutes=scenario.wait_min)
        values["review_started_at"] = started
    if scenario.kind in ("confirm", "correct"):
        completed = started + timedelta(minutes=scenario.review_min)
        values["completed_at"] = completed
    if scenario.kind == "cancel":
        cancelled = submitted + timedelta(minutes=35)
        values["cancelled_at"] = cancelled
    db.session.execute(update(XrayCase).where(XrayCase.id == case.id).values(**values)
                       .execution_options(synchronize_session=False))
    db.session.execute(update(Prediction).where(Prediction.case_id == case.id).values(created_at=screened)
                       .execution_options(synchronize_session=False))
    if completed is not None:
        db.session.execute(update(Report).where(Report.case_id == case.id).values(created_at=completed)
                           .execution_options(synchronize_session=False))
    for action, when in (("review_started", started), ("review_submitted", completed), ("case_cancelled", cancelled)):
        if when is not None:
            db.session.execute(update(AuditLog).where(AuditLog.case_id == case.id, AuditLog.action == action)
                               .values(created_at=when).execution_options(synchronize_session=False))
    db.session.commit()
    db.session.expire_all()


def seed_cases(images_folder):
    """Create the sample cases. Safe to run again: if one of the demo patients already has a case nothing is
    created (so the demonstration is never doubled); to start again, delete the instance folder."""
    report = SeedReport()
    images = read_images(images_folder)
    if images is None:
        report.skipped_reason = (f"no sample images found ({Path(images_folder) / IMAGES_CSV}). "
                                 "Create them with: python -m ml.select_demo_images")
        return report
    patients = {e: _active(e, "patient") for e in PATIENTS}
    existing = db.session.execute(
        select(XrayCase.id).where(XrayCase.patient_id.in_([p.id for p in patients.values() if p]))).first()
    if existing is not None:
        report.skipped_reason = "the demo patients already have cases - not changed (delete the instance folder to start again)"
        return report

    now = utc_now()
    for sc in sorted(SCENARIOS, key=lambda s: -s.hours_ago):          # oldest first -> case numbers rise with time
        row = {"scenario": sc, "case_id": None, "status": "", "urgency": "", "expected": "", "note": ""}
        report.rows.append(row)
        image = images.get((sc.group, sc.index))
        patient, doctor = patients.get(sc.patient), None
        if sc.doctor:
            doctor = _active(sc.doctor, "doctor")
        if image is None:
            row["note"] = f"image {sc.group} #{sc.index + 1} not in {IMAGES_CSV}"
            continue
        if patient is None or (sc.doctor and doctor is None):
            row["note"] = "account missing or not active"
            continue
        if sc.kind in ("confirm", "correct") and (image.get("true_class") or "Normal") not in Report.FINAL_CLASSES:
            row["note"] = f"unknown class {image.get('true_class')!r} in {IMAGES_CSV}"       # checked first: no half-made case
            continue
        path = Path(images_folder) / image["file"]
        if not path.is_file():
            row["note"] = f"file {image['file']} not found"
            continue
        try:
            with path.open("rb") as fh:
                case = case_service.create_case(patient, fh, consent=True, notify=False)
            if case.status == "ai_failed":
                report.ai_failed += 1
            if sc.kind in ("review", "confirm", "correct"):
                case_service.start_review(doctor, case.id)
            if sc.kind in ("confirm", "correct"):
                final, notes = _final_diagnosis(sc, case, image)
                case_service.submit_review(doctor, case.id, final, notes, notify=False)
            if sc.kind == "cancel":
                case_service.cancel_case(patient, case.id)
            _set_times(case, sc, now)
            if sc.kind in ("confirm", "correct"):                    # the PDF shows the (moved) time of signing
                done = db.session.get(XrayCase, case.id)
                report_service.store_pdf(done.report)
        except ServiceError as e:
            db.session.rollback()
            row["note"] = f"not created: {e}"
            continue
        db.session.expire_all()
        case = db.session.get(XrayCase, case.id)
        row.update(case_id=case.id, status=case.status, urgency=case.urgency or "",
                   expected=(image.get("expected_urgency") or "").lower())
        report.created += 1
        if sc.kind != "cancel" and row["expected"] and row["urgency"] != row["expected"]:
            report.urgency_differs += 1
    return report


def _final_diagnosis(sc, case, image):
    """(final class, notes) for a completed demo case. 'confirm' keeps the AI class (the true class if the AI
    failed); 'correct' sets the true class of the image, as a doctor would."""
    true_class = image.get("true_class") or "Normal"
    if sc.kind == "correct":
        ai_class = case.prediction.predicted_class if case.prediction else "no result"
        return true_class, f"Demo case. The AI suggested {ai_class}; the findings are consistent with {true_class}."
    final = case.prediction.predicted_class if case.prediction else true_class
    return final, f"Demo case. The findings are consistent with {final}."


# ------------------------------------------------------------------------------ `flask demo-check` (step 7.6, D125)
@dataclass(frozen=True)
class Check:
    """One line of `flask demo-check`. level: ok | warn | fail."""
    level: str
    name: str
    detail: str


# Who the demonstration logs in as (PHASE7_GUIDE Part 6); all of them must be active.
DEMO_PEOPLE = (("inga@medscan-test.lt", "admin"), ("laura@medscan-test.lt", "doctor"), ("tomas@medscan-test.lt", "doctor"),
               ("ruta@medscan-test.lt", "patient"), ("jonas@medscan-test.lt", "patient"), ("milda@medscan-test.lt", "patient"))
# The states the 14 scenarios lead to (9 waiting, 1 under review, 3 completed, 1 cancelled).
PLANNED_STATES = {"waiting": 9, "under_review": 1, "completed": 3, "cancelled": 1}


def planned_overdue(hours=None):
    """How many unfinished sample cases are overdue when the clinic is brand new: the scenarios older than the limit."""
    limit = hours if hours is not None else case_service.overdue_hours()
    return sum(1 for s in SCENARIOS if s.kind in ("waiting", "review") and s.hours_ago >= limit)


def _hm(hours):
    minutes = int(hours * 60)
    return f"{minutes // 60} h {minutes % 60:02d} min"


def check_ready(now=None):
    """Is the clinic ready to be shown? A list of `Check` lines, one per thing the demonstration depends on.
    It only reads: nothing is changed and no e-mail is sent. `now` (UTC, naive) exists for the tests."""
    now = now or utc_now()
    out = []

    # 1. the people the demonstration logs in as
    missing = [f"{email.split('@')[0]} ({role})" for email, role in DEMO_PEOPLE if _active(email, role) is None]
    if missing:
        out.append(Check("fail", "Demo accounts", "missing or not active: " + ", ".join(missing) + ". Run: flask seed-demo"))
    else:
        out.append(Check("ok", "Demo accounts", "administrator Inga, doctors Laura and Tomas, patients Ruta, Jonas and Milda are active"))

    # 2. the sample cases and their states
    by_status = dict(db.session.execute(select(XrayCase.status, db.func.count()).group_by(XrayCase.status)).all())
    total = sum(by_status.values())
    states = {"waiting": sum(by_status.get(s, 0) for s in case_service.WAITING), "under_review": by_status.get("under_review", 0),
              "completed": by_status.get("completed", 0), "cancelled": by_status.get("cancelled", 0)}
    if total == 0:
        out.append(Check("fail", "Sample cases", "there are no cases. Run: flask seed-demo (see PHASE7_GUIDE 1C)"))
    elif states != PLANNED_STATES or by_status.get("submitted", 0):
        out.append(Check("warn", "Sample cases", f"{total} cases ({states['waiting']} waiting, {states['under_review']} under review, "
                         f"{states['completed']} completed, {states['cancelled']} cancelled); the script expects "
                         f"{len(SCENARIOS)} ({PLANNED_STATES['waiting']} / {PLANNED_STATES['under_review']} / "
                         f"{PLANNED_STATES['completed']} / {PLANNED_STATES['cancelled']}), so some numbers on the screen will differ"))
    else:
        out.append(Check("ok", "Sample cases", f"{total} cases: {states['waiting']} waiting, {states['under_review']} under review, "
                         f"{states['completed']} completed, {states['cancelled']} cancelled"))

    # 3. freshness: the overdue marker ages in real time (D116)
    if total:
        limit = case_service.overdue_hours()
        overdue = case_service.overdue_count(now)
        planned = planned_overdue(limit)
        waiting_ages = [(now - c).total_seconds() / 3600 for c in db.session.scalars(
            select(XrayCase.submitted_at).where(XrayCase.status.in_(case_service.OPEN_STATES)))]
        next_change = min((limit - a for a in waiting_ages if a < limit), default=None)
        if overdue != planned:
            out.append(Check("warn", "Fresh data", f"{overdue} cases are overdue now; the script says {planned}. The clinic is older than "
                             "planned: start again (PHASE7_GUIDE 1C), or read the number from the screen"))
        elif next_change is not None and next_change < 1:
            out.append(Check("warn", "Fresh data", f"{overdue} cases are overdue, as planned, but the next case turns overdue in "
                             f"{_hm(max(next_change, 0))}: start again before you present"))
        else:
            left = f"; stays so for another {_hm(next_change)}" if next_change is not None else ""
            out.append(Check("ok", "Fresh data", f"{overdue} cases are overdue, as in the script{left}"))

    # 4. files of the cases (X-rays, heat-maps, PDF reports)
    if total:
        uploads, reports = Path(current_app.config["UPLOAD_FOLDER"]), Path(current_app.config["REPORT_FOLDER"])
        gone = []
        for c in db.session.scalars(select(XrayCase).where(XrayCase.status != "cancelled")):
            if c.image_filename and not (uploads / c.image_filename).is_file():
                gone.append(f"X-ray of case #{c.id}")
            if c.prediction and c.prediction.heatmap_filename and not (uploads / c.prediction.heatmap_filename).is_file():
                gone.append(f"heat-map of case #{c.id}")
            if c.report and c.report.pdf_filename and not (reports / c.report.pdf_filename).is_file():
                gone.append(f"PDF of case #{c.id}")
        if gone:
            out.append(Check("fail", "Case files", "missing: " + ", ".join(gone[:6]) + (" ..." if len(gone) > 6 else "")
                             + ". The database and the instance folder do not belong together: start again (PHASE7_GUIDE 1C)"))
        else:
            out.append(Check("ok", "Case files", "every X-ray, heat-map and PDF report is on disk"))

    # 5. the AI (the live upload of the demonstration needs it)
    service = ai_service.ai()
    if service.status()["ready"]:
        out.append(Check("ok", "AI model", service.status()["text"]))
    elif not service.enabled:
        out.append(Check("fail", "AI model", "switched off (AI_ENABLED=0): a live upload would be 'AI Failed'. Remove that line from .env"))
    else:
        weights = Path(current_app.config["MODEL_DIR"]) / "medscan_model.pt"
        expected = current_app.config["MODEL_SHA256"]
        if not weights.is_file() or not (weights.parent / "model_config.json").is_file():
            out.append(Check("fail", "AI model", "medscan_model.pt and/or model_config.json are missing (ml/models/README.md)"))
        elif not expected:
            out.append(Check("fail", "AI model", "MODEL_SHA256 is not set in .env, so the AI stays off. Run: flask model-info"))
        elif ai_service.sha256_of(weights) != expected:
            out.append(Check("fail", "AI model", "MODEL_SHA256 in .env differs from the file, so the AI stays off. Run: flask model-info"))
        else:
            out.append(Check("ok", "AI model", "model files found and the SHA-256 matches; the first request loads the model "
                             "(a few seconds, once): log in once before you present"))

    # 6. e-mail: only the mode, never a secret
    c = current_app.config
    if not c.get("MAIL_SERVER"):
        out.append(Check("ok", "E-mail", "development mode: e-mails are printed in the terminal, not sent"))
    elif not (c.get("MAIL_USERNAME") and c.get("MAIL_PASSWORD")):
        out.append(Check("warn", "E-mail", f"MAIL_SERVER is {c['MAIL_SERVER']} but the user name or password is not set: "
                         "e-mails would fail (run: flask mail-check)"))
    else:
        out.append(Check("ok", "E-mail", f"real SMTP server {c['MAIL_SERVER']}:{c['MAIL_PORT']}; the sample cases sent nothing, "
                         "but live actions will (the demo addresses are made up: use a test inbox such as Mailtrap)"))
    return out
