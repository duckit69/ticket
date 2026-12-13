"""
Idempotency-Key support for creating tickets.

A client (a store laptop that lost its connection, an app retrying after a
timeout) sends the same request again with the same header:

    Idempotency-Key: 6f1c2d0e-...   (any unique string, max 100 characters)

The first successful answer is saved and replayed, so the ticket is created
only once. The same key with a different body is refused (422).
Errors are not saved, so the client can fix the request and retry with the same key.
"""

import hashlib
import json

from django.db import IntegrityError, transaction
from rest_framework.response import Response

from apps.accounts.models import ApiClient

from .errors import Conflict, InvalidData, TicketError
from .models import IdempotencyRecord

HEADER = "Idempotency-Key"


class KeyReused(TicketError):
    http_status = 422
    code = "idempotency_key_reused"


class _NotSaved(Exception):
    def __init__(self, response):
        self.response = response


def run_idempotent(request, create) -> Response:
    """Call `create()` at most once per (caller, Idempotency-Key)."""
    key = request.headers.get(HEADER)
    if not key:
        return create()
    if len(key) > 100:
        raise InvalidData(f"{HEADER} is too long (max 100).")

    owner = _owner(request)
    request_hash = hashlib.sha256(
        json.dumps(request.data, sort_keys=True, default=str).encode()
    ).hexdigest()

    previous = IdempotencyRecord.objects.filter(owner=owner, key=key).first()
    if previous:
        return _replay(previous, request_hash)

    try:
        with transaction.atomic():
            try:
                with transaction.atomic():
                    record = IdempotencyRecord.objects.create(
                        owner=owner, key=key, request_hash=request_hash
                    )
            except IntegrityError:
                # The same key arrived twice at the same moment: the other request won.
                return _replay(IdempotencyRecord.objects.get(owner=owner, key=key), request_hash)

            response = create()
            if not 200 <= response.status_code < 300:
                raise _NotSaved(response)  # undo the record so the client can retry
            record.status_code = response.status_code
            record.response_body = response.data
            record.save()
            return response
    except _NotSaved as not_saved:
        return not_saved.response


def _replay(record: IdempotencyRecord, request_hash: str) -> Response:
    if record.request_hash != request_hash:
        raise KeyReused(f"This {HEADER} was already used with a different request.")
    if record.status_code is None:
        raise Conflict("The first request with this key is still running.")
    response = Response(record.response_body, status=record.status_code)
    response["Idempotent-Replayed"] = "true"
    return response


def _owner(request) -> str:
    if isinstance(request.auth, ApiClient):
        return f"client-{request.auth.pk}"
    return f"user-{request.user.pk}"
