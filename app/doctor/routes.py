"""Doctor pages P10-P12 (Table 4.16): review queue, completed cases, case review.
Login and the role "doctor" are checked for every route (security.require_role).
Doctors may VIEW every case; only "Start review" assigns a case, and only the assigned doctor
may submit or release it (Table 3.2, R2-R4)."""
from flask import current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from ..services import ServiceError, audit_service
from ..services import case_service as cases
from ..services import report_service
from ..web import show_error
from . import bp
from .forms import ActionForm, ReviewForm


@bp.route("/queue")
def queue():                                                          # P10, US-13, US-14
    show = request.args.get("show", "all")
    show = show if show in ("all", "waiting", "review") else "all"
    return render_template("doctor/queue.html", cases=cases.review_queue(show), show=show,
                           counts=cases.queue_counts(), form=ActionForm(),
                           overdue_n=cases.overdue_count(statuses=cases.WAITING + ("under_review",)),
                           overdue_hours=cases.overdue_hours(),
                           threshold=current_app.config["URGENCY_THRESHOLD"])


@bp.route("/completed")
def completed():                                                      # P11 (view only)
    return render_template("doctor/completed.html", cases=cases.completed_cases())


def _render_case(case, form=None, status=200):
    return render_template("doctor/case.html", case=case, form=form or ReviewForm(), action_form=ActionForm(),
                           threshold=current_app.config["URGENCY_THRESHOLD"]), status


@bp.route("/cases/<int:case_id>")
def case(case_id):                                                    # P12, US-15 - US-19, US-22
    case = cases.case_for_doctor(case_id)
    audit_service.record_access(current_user, case.id, "case_viewed")        # NFR-28, D124
    return _render_case(case)


@bp.route("/cases/<int:case_id>/image")
def case_image(case_id):                                              # C4: any doctor may view the X-ray
    case = cases.case_for_doctor(case_id)
    path = cases.image_path(case)
    audit_service.record_access(current_user, case.id, "image_viewed")       # NFR-28, D124
    return send_file(path, mimetype=case.image_mime)


@bp.route("/cases/<int:case_id>/report")
def case_report(case_id):                                            # US-08: any doctor, completed cases only (D104)
    case = cases.case_for_doctor(case_id)
    path = report_service.pdf_path(case)
    audit_service.record_access(current_user, case.id, "report_downloaded")  # NFR-28, D124
    return send_file(path, mimetype="application/pdf", as_attachment=True,
                     download_name=report_service.download_name(case))


@bp.route("/cases/<int:case_id>/heatmap")
def case_heatmap(case_id):                                            # C6 (Should), US-17: doctors only (D20, D21)
    case = cases.case_for_doctor(case_id)
    path = cases.heatmap_path(case)
    audit_service.record_access(current_user, case.id, "image_viewed")       # the heat-map is made from the X-ray
    return send_file(path, mimetype="image/png")


@bp.route("/cases/<int:case_id>/start", methods=["POST"])
def start(case_id):                                                   # T4/T5, US-15
    if ActionForm().validate_on_submit():
        try:
            cases.start_review(current_user, case_id)
            flash(f"Case #{case_id} is now assigned to you.", "success")
        except ServiceError as e:
            flash(str(e), "warning")
    return redirect(url_for("doctor.case", case_id=case_id))


@bp.route("/cases/<int:case_id>/release", methods=["POST"])
def release(case_id):                                                 # T6/T7, US-19
    if ActionForm().validate_on_submit():
        try:
            cases.release(current_user, case_id)
            flash(f"Case #{case_id} was returned to the review queue.", "success")
        except ServiceError as e:
            flash(str(e), "warning")
            return redirect(url_for("doctor.case", case_id=case_id))
    return redirect(url_for("doctor.queue"))


@bp.route("/cases/<int:case_id>/review", methods=["POST"])
def review(case_id):                                                  # T8, US-18
    form = ReviewForm()
    case = cases.case_for_doctor(case_id)
    if form.validate_on_submit():
        try:
            cases.submit_review(current_user, case_id, form.final_class.data, form.notes.data)
        except ServiceError as e:
            if e.field:                                               # a problem with the input: show the form again
                show_error(form, e)
                return _render_case(case, form)
            flash(str(e), "warning")                                  # the case changed meanwhile
            return redirect(url_for("doctor.case", case_id=case_id))
        flash(f"The result of case #{case_id} was submitted. The patient can now see it.", "success")
        return redirect(url_for("doctor.queue"))
    return _render_case(case, form)
