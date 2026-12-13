"""
Business errors raised by services.py. The API turns each into an HTTP answer
(see api_errors.py), so services never deal with HTTP.
"""


class TicketError(Exception):
    http_status = 400
    code = "invalid"

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class InvalidData(TicketError):
    http_status = 400
    code = "invalid_data"


class NotAllowed(TicketError):
    http_status = 403
    code = "not_allowed"


class Conflict(TicketError):
    """The ticket is not in a state that allows this (e.g. step already claimed)."""

    http_status = 409
    code = "conflict"


class StaleVersion(TicketError):
    """The client sent If-Match with an old version: someone changed the ticket meanwhile."""

    http_status = 412
    code = "stale_version"

    def __init__(self, current_version: int):
        super().__init__(
            "The ticket changed since you loaded it. Reload and try again.",
            {"current_version": current_version},
        )
