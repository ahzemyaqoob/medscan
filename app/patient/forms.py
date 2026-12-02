from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileRequired
from wtforms import BooleanField, SubmitField


class UploadForm(FlaskForm):
    xray = FileField("Chest X-ray image (PNG or JPEG)", validators=[FileRequired("Please choose an image file.")])
    consent = BooleanField("I agree that MedScan processes this image, including an automatic AI pre-screening, "
                           "so that a doctor can review it (GDPR Art. 9(2)(a)).")
    submit = SubmitField("Upload X-ray")


class ActionForm(FlaskForm):
    """A button-only form (CSRF token only), e.g. *Cancel this case*."""
