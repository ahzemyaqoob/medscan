from flask_wtf import FlaskForm
from wtforms import RadioField, SubmitField, TextAreaField
from wtforms.fields.choices import SelectChoice
from wtforms.validators import InputRequired, Length

from ..models import CLASSES
from ..services.case_service import NOTES_MAX


class ReviewForm(FlaskForm):
    """US-18. No default choice: the doctor must actively select the final class (D39).
    'Other' is for a finding outside the five AI classes; notes are then required (D44, checked in the service)."""
    final_class = RadioField("Final diagnosis",
                             choices=[SelectChoice(c, c) for c in CLASSES]
                             + [SelectChoice("Other", "Other finding (describe in the notes)")],
                             validators=[InputRequired("Please select the final diagnosis.")])
    notes = TextAreaField("Notes for the patient's report",
                          validators=[Length(max=NOTES_MAX, message=f"At most {NOTES_MAX} characters.")])
    submit = SubmitField("Submit result")


class ActionForm(FlaskForm):
    """Empty form: carries only the CSRF token for the Start review / Release buttons (SC-07)."""
