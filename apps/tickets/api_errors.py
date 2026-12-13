"""
Every error the API returns has the same shape, so other apps can rely on it:

    {"error": {"code": "conflict", "message": "Someone else already took this step.",
               "details": {}}}
"""

from django.core.exceptions import PermissionDenied
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from .errors import TicketError


def exception_handler(exc, context):
    if isinstance(exc, TicketError):
        return _error(exc.http_status, exc.code, exc.message, exc.details)
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, PermissionDenied):
        exc = exceptions.PermissionDenied()

    response = drf_exception_handler(exc, context)
    if response is None:
        return None  # unexpected error: Django returns a 500 and logs it

    code = getattr(exc, "default_code", "error")
    if response.status_code == status.HTTP_400_BAD_REQUEST:
        return _error(400, "invalid_data", "Some fields are missing or wrong.", response.data)
    message = response.data.get("detail", "") if isinstance(response.data, dict) else ""
    error = _error(response.status_code, str(code), str(message), {})
    for header in ("Retry-After", "WWW-Authenticate"):
        if header in response:
            error[header] = response[header]
    return error


def _error(http_status: int, code: str, message: str, details) -> Response:
    return Response(
        {"error": {"code": code, "message": message, "details": details}}, status=http_status
    )
