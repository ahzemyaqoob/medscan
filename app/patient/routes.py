"""Pages P07-P09 (Table 4.16). Login and role are already checked for every route (security.require_role)."""
from flask import flash, redirect, render_template, send_file, url_for
from flask_login import current_user

from ..services import ServiceError
from ..services import case_service as cases
from ..services import report_service
from ..web import show_error
from . import bp
from .forms import ActionForm, UploadForm


@bp.route("/cases")
def my_cases():                                                       # P07, US-05
    return render_template("patient/my_cases.html", cases=cases.cases_of_patient(current_user))


@bp.route("/upload", methods=["GET", "POST"])
def upload():                                                         # P08, US-04
    form = UploadForm()
    if form.validate_on_submit():
        try:
            case = cases.create_case(current_user, form.xray.data, form.consent.data)
        except ServiceError as e:
            show_error(form, e)                                       # message below the field (D79)
        else:
            flash(f"Your X-ray was uploaded as case #{case.id}.", "success")
            return redirect(url_for("patient.case_detail", case_id=case.id))
    return render_template("patient/upload.html", form=form)


@bp.route("/cases/<int:case_id>")
def case_detail(case_id):                                             # P09, US-06
    case = cases.case_for_patient(current_user, case_id)              # someone else's case -> 404
    return render_template("patient/case_detail.html", case=case, action_form=ActionForm())


@bp.route("/cases/<int:case_id>/cancel", methods=["POST"])
def cancel(case_id):                                                  # T9/T10, US-10 (D98)
    if ActionForm().validate_on_submit():
        try:
            cases.cancel_case(current_user, case_id)
        except ServiceError as e:
            flash(str(e), "warning")
        else:
            flash(f"Case #{case_id} was cancelled. The image was deleted.", "success")
    return redirect(url_for("patient.case_detail", case_id=case_id))


@bp.route("/cases/<int:case_id>/image")
def case_image(case_id):                                              # protected file route (SC-06, D68)
    case = cases.case_for_patient(current_user, case_id)
    return send_file(cases.image_path(case), mimetype=case.image_mime)


@bp.route("/cases/<int:case_id>/report")
def case_report(case_id):                                            # US-08: own completed case only (S2, D104)
    case = cases.case_for_patient(current_user, case_id)             # someone else's case -> 404
    return send_file(report_service.pdf_path(case), mimetype="application/pdf", as_attachment=True,
                     download_name=report_service.download_name(case))
