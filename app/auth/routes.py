"""Pages P01-P05, P17, P18 (Table 4.16)."""
from flask import current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from ..services import ServiceError
from ..services import account_service as accounts
from ..web import safe_next, show_error
from . import bp
from .forms import (DeleteAccountForm, DoctorRegisterForm, ForgotPasswordForm, LoginForm, PasswordForm, ProfileForm,
                    RegisterForm, ResetPasswordForm)

START_PAGE = {"patient": "patient.my_cases", "doctor": "doctor.queue", "admin": "admin.users"}


def start_page_for(user):
    """Each role has its own start page after login (Section 4.6.1)."""
    return url_for(START_PAGE[user.role])


def _log_in(user):
    session.clear()                                                   # fresh session after login (D72)
    login_user(user, remember=False)                                  # no "remember me" cookie (D56)
    session.permanent = True                                          # makes the 30-minute lifetime apply


@bp.route("/")
def home():                                                           # P01
    if current_user.is_authenticated:
        return redirect(start_page_for(current_user))
    return render_template("auth/home.html")


@bp.route("/login", methods=["GET", "POST"])
def login():                                                          # P02, US-02
    if current_user.is_authenticated:
        return redirect(start_page_for(current_user))
    form = LoginForm()
    email = session.get("login_email")                                # the address of the last wrong password (D119)
    if form.validate_on_submit():
        user, message = accounts.authenticate(form.email.data, form.password.data)
        if user:
            target = safe_next(request.args.get("next"))              # back to the page the user wanted
            _log_in(user)
            return redirect(target or start_page_for(user))
        email = session["login_email"] = accounts.normalise_email(form.email.data)
        if not accounts.login_state(email)["locked"]:
            flash(message, "danger")                                  # a pause is shown as a banner instead
    elif form.is_submitted() and form.email.data:
        email = accounts.normalise_email(form.email.data)             # e.g. the password was left empty
    state = accounts.login_state(email) if email else None
    if state and state["locked"] and not form.email.data:
        form.email.data = email                                       # a reload still shows whose login is paused
    limit, _, lock_minutes = accounts.throttle_settings()
    return render_template("auth/login.html", form=form, limit=limit, lock_minutes=lock_minutes,
                           state=state, lock_email=email)


@bp.route("/logout", methods=["POST"])
@login_required
def logout():                                                         # US-02: logging out ends the session
    logout_user()
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/register", methods=["GET", "POST"])
def register():                                                       # P03, US-01
    if current_user.is_authenticated:
        return redirect(start_page_for(current_user))
    form = RegisterForm()
    if form.validate_on_submit():
        try:
            user = accounts.register_patient(form.full_name.data, form.email.data, form.password.data)
        except ServiceError as e:
            show_error(form, e)
        else:
            _log_in(user)                                             # no second step: logged in straight away (D82)
            flash(f"Welcome, {user.full_name}! Your account has been created.", "success")
            return redirect(start_page_for(user))
    return render_template("auth/register.html", form=form, doctor=False)


@bp.route("/register/doctor", methods=["GET", "POST"])
def register_doctor():                                                # P04, US-12
    if current_user.is_authenticated:
        return redirect(start_page_for(current_user))
    form = DoctorRegisterForm()
    if form.validate_on_submit():
        try:
            accounts.register_doctor(form.full_name.data, form.email.data, form.password.data, form.licence_number.data)
        except ServiceError as e:
            show_error(form, e)
        else:
            flash("Your registration was received. The administrator will verify your licence number; "
                  "you can log in after approval.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/register.html", form=form, doctor=True)


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():                                                        # P05, US-03
    profile_form = ProfileForm(prefix="p", full_name=current_user.full_name)
    password_form = PasswordForm(prefix="pw")
    if profile_form.submit_profile.data and profile_form.validate_on_submit():
        try:
            accounts.update_profile(current_user, profile_form.full_name.data)
            flash("Your name has been saved.", "success")
            return redirect(url_for("auth.profile"))
        except ServiceError as e:
            show_error(profile_form, e)
    if password_form.submit_password.data and password_form.validate_on_submit():
        try:
            accounts.change_password(current_user, password_form.current_password.data, password_form.new_password.data)
        except ServiceError as e:
            show_error(password_form, e)
        else:
            _log_in(current_user._get_current_object())               # this session continues; all others end (D80)
            flash("Your password has been changed. You were logged out on all other devices.", "success")
            return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html", profile_form=profile_form, password_form=password_form,
                           delete_form=DeleteAccountForm(prefix="del"))


@bp.route("/profile/delete", methods=["POST"])
@login_required
def delete_account():                                                 # P05, US-11, A5, UC04 (D115)
    form = DeleteAccountForm(prefix="del")
    if current_user.role != "patient":
        flash("Only patient accounts can be deleted here. Doctor accounts are deactivated by the administrator.", "danger")
        return redirect(url_for("auth.profile"))
    if form.validate_on_submit():
        try:
            accounts.delete_patient_account(current_user._get_current_object(), form.password.data)
        except ServiceError as e:
            show_error(form, e)
        else:
            logout_user()
            session.clear()                                           # the session ends with the account
            flash("Your account and all your data have been deleted.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/profile.html", profile_form=ProfileForm(prefix="p", full_name=current_user.full_name),
                           password_form=PasswordForm(prefix="pw"), delete_form=form)


@bp.route("/reset-password", methods=["GET", "POST"])
def forgot_password():                                                # P17, US-28
    if current_user.is_authenticated:
        return redirect(url_for("auth.profile"))
    form = ForgotPasswordForm()
    if form.validate_on_submit():
        accounts.request_password_reset(form.email.data)
        # the same answer whether or not the address is registered (no account enumeration, SC-20)
        flash("If an account with this e-mail address exists, we have sent it a link to set a new password. "
              f"The link is valid for {current_app.config['PASSWORD_RESET_MINUTES']} minutes.", "info")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot_password.html", form=form)


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):                                            # P18, US-28
    if accounts.user_for_reset_token(token) is None:
        flash("This link is invalid, has expired or has already been used. Please request a new one.", "danger")
        return redirect(url_for("auth.forgot_password"))
    form = ResetPasswordForm()
    if form.validate_on_submit():
        try:
            accounts.reset_password(token, form.password.data)
        except ServiceError as e:
            show_error(form, e)
        else:
            logout_user()
            session.clear()
            flash("Your password has been changed. Please log in with the new password.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset_password.html", form=form)
