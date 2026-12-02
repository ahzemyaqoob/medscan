"""
notification_service: sends the e-mails E1-E7 and logs each one as sent or failed (Table 4.1, NFR-16).

E-mails never contain medical content (D32): only a notice and a link. The log (table `notification`)
stores no e-mail text.

Delivery:
  * MAIL_SERVER set in .env  -> real e-mail over SMTP (e.g. the Mailtrap test inbox, plan step 5.4)
  * MAIL_SERVER empty        -> development mode: the e-mail is printed in the terminal running `flask run`
  * tests                    -> Flask-Mail records the message instead of sending it

E1 result ready (patient) | E2 high-urgency alert (every active doctor) | E3 doctor approved | E4 doctor rejected |
E5 password reset | E6 account deactivated | E7 account active again (any role; D111).
"""
import smtplib
import threading
import time
from email.charset import QP, Charset
from email.mime.text import MIMEText
from urllib.parse import urlsplit

from flask import current_app
from flask_mail import Connection, Message as _FlaskMailMessage

from ..extensions import db, mail
from ..models import Notification, User, XrayCase

SIGNATURE = "\n\n— MedScan\nThis is an automatic message. Please do not reply."


class Message(_FlaskMailMessage):
    """Flask-Mail 0.10 sends a text with Lithuanian letters as raw 8-bit UTF-8 without telling the server
    (no BODY=8BITMIME). Most servers accept that, but a strict one may cut the 8th bit, so "Rūta" would
    arrive as "Rta" or garbage. Quoted-printable keeps every byte below 128, so any server passes it on (D108)."""

    def _mimetext(self, text, subtype="plain"):
        charset = Charset(self.charset or "utf-8")
        charset.body_encoding = QP
        return MIMEText(text, _subtype=subtype, _charset=charset)


class _TimeoutConnection(Connection):
    """Flask-Mail 0.10 opens the SMTP connection without a time limit. A mail server that does not answer
    would then freeze the doctor's "Submit" or the administrator's "Approve" click for minutes (D108).
    This is the same code as Flask-Mail's, with a time limit added."""

    def configure_host(self):
        timeout = current_app.config["MAIL_TIMEOUT_SECONDS"]
        if self.mail.use_ssl:
            host = smtplib.SMTP_SSL(self.mail.server, self.mail.port, timeout=timeout)
        else:
            host = smtplib.SMTP(self.mail.server, self.mail.port, timeout=timeout)
        host.set_debuglevel(int(self.mail.debug))
        if self.mail.use_tls:
            host.starttls()
        if self.mail.username and self.mail.password:
            host.login(self.mail.username, self.mail.password)
        return host


def link(endpoint, **values):
    """Full address of a MedScan page for use in an e-mail. The start comes from the setting PUBLIC_URL,
    never from the Host header of the request: a forged header would otherwise decide where the link in
    a reset e-mail points to (D107, SC-20). Works without a web request too (e.g. from a command)."""
    base = urlsplit(current_app.config["PUBLIC_URL"])
    adapter = current_app.url_map.bind(base.netloc, script_name=base.path or "/", url_scheme=base.scheme)
    return adapter.build(endpoint, values, force_external=True)


def _deliver(msg):
    if current_app.config.get("MAIL_SERVER") or current_app.testing:
        with _TimeoutConnection(current_app.extensions["mail"]) as connection:
            connection.send(msg)
    else:
        current_app.logger.warning(
            "\n" + "=" * 70 + "\nDEVELOPMENT E-MAIL (not sent: MAIL_SERVER is not set in .env)\n"
            f"To: {msg.recipients[0]}\nSubject: {msg.subject}\n\n{msg.body}\n" + "=" * 70)


def send(user, type_, subject, body, case=None):
    """Send one e-mail and log it. Never raises: a failed e-mail must not stop the user's action (NFR-16).
    Returns "sent" or "failed"."""
    status = "sent"
    try:
        _deliver(Message(subject=f"MedScan: {subject}", recipients=[user.email], body=body + SIGNATURE,
                         sender=current_app.config["MAIL_DEFAULT_SENDER"]))
    except Exception:                                           # SMTP down, wrong password, time-out, ...
        status = "failed"
        current_app.logger.exception("e-mail %s to user %s failed", type_, user.id)   # no content in the log
    try:
        db.session.add(Notification(user_id=user.id, case_id=case.id if case else None, type=type_, status=status))
        db.session.commit()
    except Exception:           # e.g. the database was not upgraded (`flask db upgrade`) and refuses the new type (D113)
        db.session.rollback()
        current_app.logger.exception("the log row for e-mail %s to user %s could not be saved", type_, user.id)
    return status


def last_sent(user, type_):
    """Time of the most recent e-mail of this type to this user (used to limit repeated e-mails)."""
    return db.session.execute(db.select(db.func.max(Notification.created_at))
                              .where(Notification.user_id == user.id, Notification.type == type_)).scalar()


def password_reset(user, link_, minutes):
    """E5 (US-28): link to set a new password."""
    body = (f"Hello {user.full_name},\n\n"
            f"someone (hopefully you) asked to reset the password of your MedScan account.\n"
            f"To choose a new password, open this link within {minutes} minutes:\n\n{link_}\n\n"
            "The link works only once. If you did not ask for this, ignore this e-mail; "
            "your password stays unchanged.")
    return send(user, "password_reset", "reset your password", body)


def result_ready(patient, case):
    """E1 (US-09): tells the patient that the doctor has finished. The result itself is NOT in the e-mail (D32);
    the link leads to the case page, and the login page appears first if the patient is not logged in."""
    if patient.status != "active":                      # a deactivated account cannot log in, so a link is useless
        return None
    body = (f"Hello {patient.full_name},\n\n"
            f"a doctor has finished reviewing your case #{case.id}. Your result is ready.\n"
            f"To read it, log in to MedScan:\n\n{link('patient.case_detail', case_id=case.id)}\n\n"
            "For your privacy, the result itself is not part of this e-mail.")
    return send(patient, "result_ready", "your result is ready", body, case=case)


def doctor_approved(doctor):
    """E3 (US-23): the administrator approved the registration."""
    body = (f"Hello {doctor.full_name},\n\n"
            "your doctor registration has been approved. You can now log in:\n\n"
            f"{link('auth.login')}")
    return send(doctor, "doctor_approved", "your account has been approved", body)


def doctor_rejected(doctor):
    """E4 (US-23): the administrator rejected the registration. No reason is given in the e-mail."""
    body = (f"Hello {doctor.full_name},\n\n"
            "your doctor registration was not approved.\n"
            "If you think this is a mistake, please contact the clinic.")
    return send(doctor, "doctor_rejected", "your registration was not approved", body)


def account_deactivated(user):
    """E6 (US-24, D111): the administrator deactivated the account, whatever its role. No reason and no link:
    the person cannot log in any more, and the e-mail says whom to ask."""
    body = (f"Hello {user.full_name},\n\n"
            "your MedScan account has been deactivated by the administrator. You cannot log in for now.\n"
            "If you think this is a mistake, please contact the clinic.")
    return send(user, "account_deactivated", "your account has been deactivated", body)


def account_reactivated(user):
    """E7 (US-24, D111): the administrator activated the account again."""
    body = (f"Hello {user.full_name},\n\n"
            "your MedScan account is active again. You can log in:\n\n"
            f"{link('auth.login')}")
    return send(user, "account_reactivated", "your account is active again", body)


def _send_alert(case_id, doctor_ids):
    """Sends E2 to each doctor, one after the other, with the pause MAIL_MIN_INTERVAL_SECONDS between two e-mails.
    A doctor who was deactivated in the meantime gets nothing. Each e-mail is logged as sent or failed."""
    pause = current_app.config["MAIL_MIN_INTERVAL_SECONDS"]
    for n, doctor_id in enumerate(doctor_ids):
        if n and pause:
            time.sleep(pause)
        doctor = db.session.get(User, doctor_id)
        if doctor is None or doctor.status != "active":
            continue
        body = (f"Hello {doctor.full_name},\n\n"
                f"a new high-urgency case (#{case_id}) is waiting in the MedScan review queue.\n"
                f"To see it, log in:\n\n{link('doctor.queue')}\n\n"
                "For privacy, no medical details are part of this e-mail.")
        send(doctor, "high_urgency_alert", f"new high-urgency case #{case_id}", body,
             case=db.session.get(XrayCase, case_id))


def high_urgency_alert(case_id, doctor_ids):
    """E2 (US-20, D29, D112): tells every active doctor that a High case is waiting. The e-mails go out in a
    background thread: with several doctors and a pause between e-mails the patient must not wait for them
    (the upload page appears at once). In tests the thread is not used, so the result can be checked."""
    app = current_app._get_current_object()
    if app.testing:
        _send_alert(case_id, doctor_ids)
        return

    def run():
        with app.app_context():
            try:
                _send_alert(case_id, doctor_ids)
            except Exception:
                app.logger.exception("high-urgency alert for case %s stopped", case_id)

    threading.Thread(target=run, name=f"alert-case-{case_id}", daemon=True).start()


def mail_settings():
    """The e-mail settings in words, for `flask mail-check`. The password is never included."""
    c = current_app.config
    return {"server": c.get("MAIL_SERVER") or "(empty: development mode, e-mails are printed, not sent)",
            "port": c["MAIL_PORT"], "tls": "on" if c["MAIL_USE_TLS"] else "off",
            "username": "set" if c.get("MAIL_USERNAME") else "NOT set",
            "password": "set" if c.get("MAIL_PASSWORD") else "NOT set",
            "sender": c["MAIL_DEFAULT_SENDER"], "public_url": c["PUBLIC_URL"],
            "timeout": c["MAIL_TIMEOUT_SECONDS"], "pause": c["MAIL_MIN_INTERVAL_SECONDS"]}


def send_test(address):
    """`flask mail-check`: one test e-mail without any patient data. Returns (True, "") or (False, reason)."""
    try:
        _deliver(Message(subject="MedScan: test e-mail", recipients=[address],
                         body="This is a test message from MedScan. The e-mail settings work." + SIGNATURE,
                         sender=current_app.config["MAIL_DEFAULT_SENDER"]))
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
