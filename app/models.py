"""
Database models = the 6 tables of thesis Section 4.3 (Figure 4.3, Tables 4.6-4.9) and the helper table
login_throttle (D117).

They reproduce docs/database/schema.sql exactly: same columns, same CHECK rules, same foreign-key
behaviour on delete, same index names. tests/test_models_schema.py runs the 31 schema tests against
the database created from these models, to prove it.

All timestamps are stored in UTC (D47). Use utc_now() to get the current time.
"""
import hashlib
from datetime import datetime, timezone

from flask_login import UserMixin
from sqlalchemy import CheckConstraint, Index

from .extensions import db

CLASSES = ("Bacterial Pneumonia", "COVID-19", "Emphysema", "Normal", "Viral Pneumonia")


def utc_now():
    """Current time in UTC, without time-zone info (SQLite stores it as ISO 8601 text)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _in(column, values):
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# ---------------------------------------------------------------------------------------------
# 1. user (Table 4.6)
# ---------------------------------------------------------------------------------------------
class User(UserMixin, db.Model):
    __tablename__ = "user"

    ROLES = ("patient", "doctor", "admin")
    STATUSES = ("pending", "active", "rejected", "deactivated")      # Table 3.3 ("deleted" = row removed)

    id = db.Column(db.Integer, primary_key=True)
    role = db.Column(db.Text, nullable=False)
    status = db.Column(db.Text, nullable=False)
    full_name = db.Column(db.Text, nullable=False)
    email = db.Column(db.String(254, collation="NOCASE"), nullable=False, unique=True)
    password_hash = db.Column(db.Text, nullable=False)
    licence_number = db.Column(db.Text)                               # doctors only
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    approved_at = db.Column(db.DateTime)                              # doctors: approved / rejected
    approved_by_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    last_login_at = db.Column(db.DateTime)

    approved_by = db.relationship("User", remote_side=[id])

    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="role"),
        CheckConstraint(_in("status", STATUSES), name="status"),
        CheckConstraint("length(trim(full_name)) > 0", name="full_name"),
        CheckConstraint("(role = 'doctor') = (licence_number IS NOT NULL)", name="licence_only_doctors"),
        CheckConstraint("status IN ('active', 'deactivated') OR role = 'doctor'", name="pending_only_doctors"),
        Index("ix_user_role_status", "role", "status"),
    )

    # Flask-Login: only Active accounts may be logged in. Because UserMixin.is_authenticated
    # returns is_active, an account that is deactivated later is treated as logged out at once.
    @property
    def is_active(self):
        return self.status == "active"

    @property
    def password_fingerprint(self):
        """Short fingerprint of the password hash. It changes whenever the password changes, which
        ends all other sessions (get_id) and makes a used password-reset link invalid (D80, SC-20)."""
        return hashlib.sha256(self.password_hash.encode()).hexdigest()[:16]

    def get_id(self):
        """Stored in the session cookie by Flask-Login: '<id>:<fingerprint>' (checked in load_user)."""
        return f"{self.id}:{self.password_fingerprint}"

    def __repr__(self):
        return f"<User {self.id} {self.role} {self.status}>"


# ---------------------------------------------------------------------------------------------
# 2. xray_case (Table 4.7) - one uploaded chest X-ray and its lifecycle (Tables 4.2, 4.3)
# ---------------------------------------------------------------------------------------------
class XrayCase(db.Model):
    __tablename__ = "xray_case"

    STATUSES = ("submitted", "ai_screened", "ai_failed", "under_review", "completed", "cancelled")
    URGENCIES = ("high", "medium", "low")
    MIME_TYPES = ("image/png", "image/jpeg")
    # What the patient sees (Table 4.2, D35): the AI outcome stays hidden.
    PATIENT_LABEL = {"submitted": "Submitted", "ai_screened": "Waiting for review",
                     "ai_failed": "Waiting for review", "under_review": "Under review",
                     "completed": "Result ready", "cancelled": "Cancelled"}

    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    status = db.Column(db.Text, nullable=False, default="submitted", server_default="submitted")
    urgency = db.Column(db.Text)
    urgency_reason = db.Column(db.Text)
    image_filename = db.Column(db.Text, unique=True)
    image_mime = db.Column(db.Text)
    image_size_bytes = db.Column(db.Integer)
    ai_error = db.Column(db.Text)
    assigned_doctor_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="RESTRICT"))
    submitted_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    screened_at = db.Column(db.DateTime)
    review_started_at = db.Column(db.DateTime)
    completed_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)
    high_alert_sent_at = db.Column(db.DateTime)

    patient = db.relationship("User", foreign_keys=[patient_id],
                              backref=db.backref("cases", passive_deletes=True, lazy="dynamic"))
    assigned_doctor = db.relationship("User", foreign_keys=[assigned_doctor_id])
    prediction = db.relationship("Prediction", uselist=False, back_populates="case", passive_deletes=True)
    report = db.relationship("Report", uselist=False, back_populates="case", passive_deletes=True)

    __table_args__ = (
        CheckConstraint(_in("status", STATUSES), name="status"),
        CheckConstraint(_in("urgency", URGENCIES), name="urgency"),
        CheckConstraint(_in("image_mime", MIME_TYPES), name="image_mime"),
        CheckConstraint("image_size_bytes BETWEEN 1 AND 10485760", name="image_size"),
        CheckConstraint("(status IN ('under_review', 'completed')) = (assigned_doctor_id IS NOT NULL)",
                        name="doctor_while_reviewed"),
        CheckConstraint("(status IN ('ai_screened', 'ai_failed', 'under_review', 'completed')) = (urgency IS NOT NULL)",
                        name="urgency_when_screened"),
        CheckConstraint("(status = 'cancelled') = (image_filename IS NULL)", name="image_unless_cancelled"),
        CheckConstraint("status <> 'ai_failed' OR urgency = 'medium'", name="failed_ai_medium"),
        CheckConstraint("status = 'submitted' OR status = 'cancelled' OR screened_at IS NOT NULL", name="screened_at"),
        CheckConstraint("status <> 'completed' OR completed_at IS NOT NULL", name="completed_at"),
        CheckConstraint("status <> 'cancelled' OR cancelled_at IS NOT NULL", name="cancelled_at"),
        Index("ix_case_queue", "status", "urgency", "submitted_at"),
        Index("ix_case_patient", "patient_id", "submitted_at"),
        Index("ix_case_doctor", "assigned_doctor_id"),
    )

    @property
    def patient_label(self):
        return self.PATIENT_LABEL[self.status]

    def __repr__(self):
        return f"<XrayCase #{self.id} {self.status}>"


# ---------------------------------------------------------------------------------------------
# 3. prediction (Table 4.8) - the AI suggestion; used from Phase 4
# ---------------------------------------------------------------------------------------------
class Prediction(db.Model):
    __tablename__ = "prediction"

    id = db.Column(db.Integer, primary_key=True)
    case_id = db.Column(db.Integer, db.ForeignKey("xray_case.id", ondelete="CASCADE"), nullable=False, unique=True)
    predicted_class = db.Column(db.Text, nullable=False)
    confidence = db.Column(db.Float, nullable=False)
    probabilities = db.Column(db.JSON, nullable=False)
    heatmap_filename = db.Column(db.Text, unique=True)
    model_name = db.Column(db.Text, nullable=False)
    model_version = db.Column(db.Text, nullable=False)
    inference_ms = db.Column(db.Float, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    case = db.relationship("XrayCase", back_populates="prediction")

    __table_args__ = (
        CheckConstraint(_in("predicted_class", CLASSES), name="predicted_class"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence"),
        CheckConstraint("json_valid(probabilities)", name="probabilities_json"),
        CheckConstraint("inference_ms >= 0", name="inference_ms"),
    )


# ---------------------------------------------------------------------------------------------
# 4. report (Table 4.9) - the doctor's final, signed result; used from Phase 4
# ---------------------------------------------------------------------------------------------
class Report(db.Model):
    __tablename__ = "report"

    FINAL_CLASSES = CLASSES + ("Other",)

    id = db.Column(db.Integer, primary_key=True)
    case_id = db.Column(db.Integer, db.ForeignKey("xray_case.id", ondelete="CASCADE"), nullable=False, unique=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="RESTRICT"), nullable=False)
    final_class = db.Column(db.Text, nullable=False)
    notes = db.Column(db.Text)
    agrees_with_ai = db.Column(db.Boolean(create_constraint=False))   # NULL when the AI had failed
    pdf_filename = db.Column(db.Text, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    case = db.relationship("XrayCase", back_populates="report")
    doctor = db.relationship("User")

    __table_args__ = (
        CheckConstraint(_in("final_class", FINAL_CLASSES), name="final_class"),
        CheckConstraint("agrees_with_ai IN (0, 1)", name="agrees_with_ai"),
        CheckConstraint("final_class <> 'Other' OR length(trim(coalesce(notes, ''))) > 0", name="other_needs_notes"),
        Index("ix_report_doctor", "doctor_id"),
    )


# ---------------------------------------------------------------------------------------------
# 5.-7. supporting tables (Should / Could) - used from Phases 5-7
# ---------------------------------------------------------------------------------------------
class Notification(db.Model):
    """Log of e-mails sent. Stores no e-mail content (D32)."""
    __tablename__ = "notification"
    TYPES = ("result_ready", "high_urgency_alert", "doctor_approved", "doctor_rejected", "password_reset",
             "account_deactivated", "account_reactivated")

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    case_id = db.Column(db.Integer, db.ForeignKey("xray_case.id", ondelete="CASCADE"))
    type = db.Column(db.Text, nullable=False)
    status = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        CheckConstraint(_in("type", TYPES), name="type"),
        CheckConstraint("status IN ('sent', 'failed')", name="status"),
    )


class AuditLog(db.Model):
    """Who did what with which case (or, for account actions, to which account). No medical content (D48).
    user_id = the person who acted; case_id = the case concerned; target_user_id = the account that an
    administrator approved, rejected, deactivated or reactivated (step 7.3, D124). All three are emptied by the
    database when the row they point to is deleted, so an erased patient leaves no name behind."""
    __tablename__ = "audit_log"
    ACTIONS = ("case_viewed", "image_viewed", "review_started", "case_released", "review_submitted",
               "case_cancelled", "report_downloaded", "user_approved", "user_rejected",
               "user_deactivated", "user_reactivated")

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    case_id = db.Column(db.Integer, db.ForeignKey("xray_case.id", ondelete="SET NULL"))
    target_user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    action = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    user = db.relationship("User", foreign_keys=[user_id])
    target = db.relationship("User", foreign_keys=[target_user_id])

    __table_args__ = (
        CheckConstraint(_in("action", ACTIONS), name="action"),
        Index("ix_audit_case", "case_id", "created_at"),
    )


class LoginThrottle(db.Model):
    """Failed logins per e-mail address (SC-03, NFR-26, D117). One row per address that failed recently. The
    key is the SHA-256 of the normalised e-mail, so addresses of strangers are not stored and an unknown
    address is counted exactly like a known one (no way to find out which accounts exist)."""
    __tablename__ = "login_throttle"

    key_hash = db.Column(db.String(64), primary_key=True)
    failures = db.Column(db.Integer, nullable=False)
    window_started_at = db.Column(db.DateTime, nullable=False)     # first failure of the current window
    locked_until = db.Column(db.DateTime)                          # set when the limit was reached

    __table_args__ = (CheckConstraint("failures >= 1", name="failures"),)
