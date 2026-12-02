"""Services = the business rules (thesis Section 4.1, Table 4.1). Routes call these; they never
query the database or call the AI themselves (strict layering, D61, NFR-30)."""


class ServiceError(Exception):
    """A rule was violated. The message is safe to show to the user.

    `field` names the form field the message belongs to, so that the page can show it
    directly below that field instead of at the top of the page (D79)."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field
