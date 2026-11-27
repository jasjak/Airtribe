import copy
import hashlib
import json
import threading
from typing import Any, Callable

from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response

from .errors import error_response

_IDEMPOTENCY_LOCK = threading.Lock()
_IDEMPOTENCY_STORE: dict[str, dict[str, Any]] = {}


def clear_idempotency_store() -> None:
    """Clear all stored idempotency entries."""
    with _IDEMPOTENCY_LOCK:
        _IDEMPOTENCY_STORE.clear()


def _canonical_body_digest(request: Request) -> str:
    """Return a SHA-256 digest of the request path and canonical JSON body."""
    payload = request.data if request.data is not None else {}
    canonical_json = json.dumps(
        {"path": request.path, "body": payload},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def _replay_or_conflict(existing: dict[str, Any], body_digest: str) -> Response:
    if existing["body"] != body_digest:
        return error_response(
            code="IDEMPOTENCY_CONFLICT",
            message="Idempotency-Key was already used with a different request payload",
            details=[
                {
                    "field": "Idempotency-Key",
                    "issue": "cannot reuse key with a different request body",
                }
            ],
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )
    cached_resp = existing["response"]
    return Response(
        copy.deepcopy(cached_resp["data"]),
        status=cached_resp["status"],
    )


def run_idempotent(
    request: Request,
    handler: Callable[[], Response],
) -> Response:
    """Enforce optional Idempotency-Key semantics, caching only 2xx responses."""
    raw_key = request.headers.get("Idempotency-Key")
    key = raw_key.strip() if isinstance(raw_key, str) else ""
    if not key:
        return handler()

    body_digest = _canonical_body_digest(request)

    with _IDEMPOTENCY_LOCK:
        existing = _IDEMPOTENCY_STORE.get(key)
        if existing is not None:
            return _replay_or_conflict(existing, body_digest)

    response = handler()

    if 200 <= response.status_code < 300:
        with _IDEMPOTENCY_LOCK:
            existing = _IDEMPOTENCY_STORE.get(key)
            if existing is not None:
                return _replay_or_conflict(existing, body_digest)
            _IDEMPOTENCY_STORE[key] = {
                "body": body_digest,
                "response": {
                    "data": copy.deepcopy(response.data),
                    "status": response.status_code,
                },
            }

    return response
