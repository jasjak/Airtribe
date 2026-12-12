import uuid
from typing import Any

from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    ErrorDetail,
    MethodNotAllowed,
    NotFound,
    ParseError,
    ValidationError,
)
from rest_framework.response import Response
from rest_framework.views import exception_handler


class ConflictError(APIException):
    """HTTP 409 Conflict exception for business or uniqueness conflicts."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "Resource conflict."
    default_code = "conflict"


def parse_uuid(value: Any, field_name: str = "id") -> uuid.UUID:
    """Parse a UUID string or raise a DRF ValidationError with a clear message."""
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValidationError({field_name: f"Invalid UUID format: '{value}'."}) from exc


def _collect_error_details(detail: Any, prefix: str = "") -> list[tuple[str, str, str]]:
    """Collect (field, message, code) tuples from nested DRF error structures."""
    items: list[tuple[str, str, str]] = []
    if isinstance(detail, dict):
        for key, value in detail.items():
            field = f"{prefix}.{key}" if prefix else str(key)
            items.extend(_collect_error_details(value, prefix=field))
    elif isinstance(detail, list):
        for value in detail:
            items.extend(_collect_error_details(value, prefix=prefix))
    elif isinstance(detail, ErrorDetail):
        items.append((prefix or "non_field_errors", str(detail), detail.code))
    elif detail is not None:
        items.append((prefix or "non_field_errors", str(detail), "invalid"))
    return items


def _integrity_error_message(exc: IntegrityError) -> str:
    """Translate PostgreSQL IntegrityError text into a readable conflict message."""
    raw = str(exc)
    lower = raw.lower()
    if "unique_workspace_member" in lower or ("workspace_id" in lower and "user_id" in lower):
        return "User is already a member of this workspace."
    if "email" in lower:
        return "A user with this email already exists."
    if "phone" in lower:
        return "A user with this phone number already exists."
    if "tag" in lower and "name" in lower:
        return "A tag with this name already exists."
    if "unique_document_version_number" in lower:
        return "Document version number conflict occurred."
    if "unique_idempotency_key_method_path" in lower:
        return "Idempotency key conflict occurred."
    return "A record with conflicting unique values already exists."


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Return consistent JSON {'error': '...'} responses across DRF and Django errors."""
    if isinstance(exc, ObjectDoesNotExist):
        exc = Http404(str(exc))

    if isinstance(exc, DjangoValidationError):
        message = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)

    if isinstance(exc, IntegrityError):
        return Response(
            {"error": _integrity_error_message(exc)},
            status=status.HTTP_409_CONFLICT,
        )

    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, (Http404, NotFound)):
        detail = getattr(exc, "detail", "Resource not found.")
        return Response(
            {"error": str(detail) if detail else "Resource not found."},
            status=status.HTTP_404_NOT_FOUND,
        )

    if isinstance(exc, ParseError):
        return Response(
            {"error": f"Malformed request payload: {exc.detail}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, MethodNotAllowed):
        return Response(
            {"error": str(exc.detail)},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    if isinstance(exc, ValidationError):
        entries = _collect_error_details(exc.detail)
        codes = {code for _, _, code in entries}
        messages = [
            msg if field == "non_field_errors" else f"{field}: {msg}"
            for field, msg, _ in entries
        ]
        combined_message = "; ".join(messages) if messages else "Validation failed."

        if codes and codes.issubset({"unique", "unique_together"}):
            return Response(
                {"error": combined_message, "details": response.data},
                status=status.HTTP_409_CONFLICT,
            )

        if codes == {"does_not_exist"}:
            return Response(
                {"error": combined_message, "details": response.data},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(
            {"error": combined_message, "details": response.data},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, APIException):
        return Response(
            {"error": str(exc.detail)},
            status=response.status_code,
        )

    return Response(
        {"error": "Request failed.", "details": response.data},
        status=response.status_code,
    )
