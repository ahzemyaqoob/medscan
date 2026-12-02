"""Administrator pages P13-P16 and P19 (Table 4.16): users, doctor approvals, technical case list, statistics, audit log.
The administrator never sees medical content or the patient behind a case (D21)."""
from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm

from ..models import User
from ..services import ServiceError, audit_service
from ..services import account_service as accounts
from ..services import case_service as cases
from ..services.ai_service import ai
from . import bp


class ActionForm(FlaskForm):
    """Empty form: carries only the CSRF token for the action buttons (SC-07)."""


@bp.route("/users")
def users():                                                          # P13, US-24
    q = request.args.get("q", "").strip()
    role = request.args.get("role", "")
    status = request.args.get("status", "")
    return render_template("admin/users.html", users=accounts.search_users(q, role, status), q=q, role=role,
                           status=status, roles=User.ROLES, statuses=User.STATUSES, form=ActionForm())


@bp.route("/users/<int:user_id>/<any(deactivate, reactivate):action>", methods=["POST"])
def set_active(user_id, action):                                      # US-24, D3
    if ActionForm().validate_on_submit():
        try:
            user, released, mail_status = accounts.set_active(current_user, user_id, active=(action == "reactivate"))
            note = f" {released} case{'s were' if released != 1 else ' was'} returned to the review queue." if released else ""
            flash(f"The account of {user.full_name} was {action}d.{note}", "success")
            if mail_status == "failed":                 # NFR-16: the change stands; the administrator can tell the person
                flash("The e-mail to this person could not be sent. Please tell them yourself.", "warning")
        except ServiceError as e:
            flash(str(e), "danger")
    return redirect(request.referrer or url_for("admin.users"))


@bp.route("/approvals")
def approvals():                                                      # P14, US-23
    return render_template("admin/approvals.html", doctors=accounts.pending_doctors(), form=ActionForm())


@bp.route("/approvals/<int:user_id>/<any(approve, reject):action>", methods=["POST"])
def decide(user_id, action):                                          # US-23, D2
    if ActionForm().validate_on_submit():
        try:
            doctor, mail_status = accounts.decide_doctor(current_user, user_id, approve=(action == "approve"))
            flash(f"Dr {doctor.full_name} was {'approved' if action == 'approve' else 'rejected'}.", "success")
            if mail_status == "failed":                 # NFR-33: say so, the administrator can tell the doctor
                flash("The e-mail to the doctor could not be sent. Please tell the doctor yourself.", "warning")
        except ServiceError as e:
            flash(str(e), "danger")
    return redirect(url_for("admin.approvals"))


@bp.route("/cases")
def case_list():                                                      # P15, US-25 (technical list, D7)
    show = "all" if request.args.get("show") == "all" else "open"
    return render_template("admin/cases.html", cases=cases.admin_cases(show), show=show,
                           labels=cases.ADMIN_LABEL, ai_status=ai().status(), form=ActionForm())


@bp.route("/cases/<int:case_id>/release", methods=["POST"])
def release_case(case_id):                                            # US-25, T6/T7
    if ActionForm().validate_on_submit():
        try:
            cases.release(current_user, case_id, by_admin=True)
            flash(f"Case #{case_id} was returned to the review queue.", "success")
        except ServiceError as e:
            flash(str(e), "danger")
    return redirect(url_for("admin.case_list"))


@bp.route("/statistics")
def statistics():                                                     # P16, US-26 (aggregated only, D21)
    stats = cases.statistics(request.args.get("days"))
    return render_template("admin/statistics.html", s=stats, choices=current_app.config["STATS_DAYS_CHOICES"])


@bp.route("/audit")
def audit():                                                          # P19, US-29 (no patient names, D21, D124)
    filters = audit_service.parse_filters(request.args)
    return render_template("admin/audit.html", f=filters, result=audit_service.search(filters),
                           groups=audit_service.GROUPS, labels=audit_service.LABELS, staff=audit_service.staff(),
                           days_choices=current_app.config["AUDIT_DAYS_CHOICES"])
