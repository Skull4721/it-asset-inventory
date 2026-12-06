"""Use-case functions: the only code that writes to the database.

Every state change also records an audit-log entry.
"""


class ServiceError(ValueError):
    """A business rule rejected the request. ``errors`` is safe to show to users."""

    def __init__(self, errors: list[str] | str) -> None:
        self.errors = [errors] if isinstance(errors, str) else errors
        super().__init__("; ".join(self.errors))
