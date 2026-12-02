from flask_wtf import FlaskForm
from wtforms import EmailField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length

# E-mail format is checked once, in account_service.check_email (D78), so that the website and the
# `flask create-admin` command use exactly the same rule.


class LoginForm(FlaskForm):
    email = EmailField("E-mail", validators=[DataRequired("Please enter your e-mail address."), Length(max=254)])
    password = PasswordField("Password", validators=[DataRequired("Please enter your password.")])
    submit = SubmitField("Log in")


class RegisterForm(FlaskForm):
    full_name = StringField("Full name", validators=[DataRequired("Please enter your name."), Length(max=120)])
    email = EmailField("E-mail", validators=[DataRequired("Please enter your e-mail address."), Length(max=254)])
    password = PasswordField("Password", validators=[DataRequired("Please choose a password."),
                                                     Length(min=8, message="At least 8 characters.")])
    confirm = PasswordField("Repeat password", validators=[DataRequired("Please repeat the password."),
                                                           EqualTo("password", message="The passwords do not match.")])
    submit = SubmitField("Create account")


class DoctorRegisterForm(RegisterForm):
    licence_number = StringField("Medical licence number", validators=[DataRequired("Please enter your licence number."), Length(max=40)])
    submit = SubmitField("Register as doctor")


class ProfileForm(FlaskForm):
    full_name = StringField("Full name", validators=[DataRequired("Please enter your name."), Length(max=120)])
    submit_profile = SubmitField("Save name")


class PasswordForm(FlaskForm):
    current_password = PasswordField("Current password", validators=[DataRequired("Please enter your current password.")])
    new_password = PasswordField("New password", validators=[DataRequired("Please choose a new password."),
                                                             Length(min=8, message="At least 8 characters.")])
    confirm = PasswordField("Repeat new password", validators=[DataRequired("Please repeat the new password."),
                                                               EqualTo("new_password", message="The passwords do not match.")])
    submit_password = SubmitField("Change password")


class DeleteAccountForm(FlaskForm):
    password = PasswordField("Your password", validators=[DataRequired("Please enter your password to confirm.")])
    submit_delete = SubmitField("Delete permanently")


class ForgotPasswordForm(FlaskForm):
    email = EmailField("E-mail of your account", validators=[DataRequired("Please enter your e-mail address."), Length(max=254)])
    submit = SubmitField("Send reset link")


class ResetPasswordForm(FlaskForm):
    password = PasswordField("New password", validators=[DataRequired("Please choose a new password."),
                                                         Length(min=8, message="At least 8 characters.")])
    confirm = PasswordField("Repeat new password", validators=[DataRequired("Please repeat the new password."),
                                                               EqualTo("password", message="The passwords do not match.")])
    submit = SubmitField("Set new password")
