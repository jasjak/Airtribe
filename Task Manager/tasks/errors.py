from typing import Any

from django.core.exceptions import ObjectDoesNotExist
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    MethodNotAllowed,
    NotFound,
    ParseError,
    ValidationError,
)
from rest_framework.response import Response
from rest_framework.views import exception_handler


def _normalize_details(details: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Ensure every detail entry is a {'field': str, 'issue': str} object."""
    if not details:
        return []
    normalized: list[dict[str, str]] = []
    for item in details:
        if isinstance(item, dict):
            normalized.append(
                {
                    "field": str(item.get("field", "non_field_errors")),
                    "issue": str(item.get("issue", "Invalid value")),
                }
            )
        else:
            normalized.append({"field": "non_field_errors", "issue": str(item)})
    return normalized


def error_response(
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
    status_code: int = status.HTTP_400_BAD_REQUEST,
) -> Response:
    """Build a DRF Response matching the unified API error schema."""
    return Response(
        {
            "error": {
                "code": str(code),
                "message": str(message),
                "details": _normalize_details(details),
            }
        },
        status=status_code,
    )


def serializer_errors_to_details(
    serializer_errors: Any,
    parent_field: str = "",
) -> list[dict[str, str]]:
    """Flatten nested DRF serializer errors into [{'field': str, 'issue': str}] entries."""
    details: list[dict[str, str]] = []

    if isinstance(serializer_errors, dict):
        for field_name, value in serializer_errors.items():
            key = f"{parent_field}.{field_name}" if parent_field else str(field_name)
            details.extend(serializer_errors_to_details(value, parent_field=key))
    elif isinstance(serializer_errors, list):
        for index, item in enumerate(serializer_errors):
            if isinstance(item, (dict, list)):
                indexed_field = f"{parent_field}[{index}]" if parent_field else f"[{index}]"
                details.extend(serializer_errors_to_details(item, parent_field=indexed_field))
            else:
                details.append(
                    {
                        "field": parent_field or "non_field_errors",
                        "issue": str(item),
                    }
                )
    elif serializer_errors is not None:
        details.append(
            {
                "field": parent_field or "non_field_errors",
                "issue": str(serializer_errors),
            }
        )

    return details


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Convert all DRF and Django HTTP exceptions into the unified error schema."""
    if isinstance(exc, ObjectDoesNotExist):
        exc = Http404(str(exc))

    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, (Http404, NotFound)):
        detail_msg = str(getattr(exc, "detail", "Resource not found"))
        return error_response(
            code="NOT_FOUND",
            message="Resource not found",
            details=[{"field": "id", "issue": detail_msg}],
            status_code=status.HTTP_404_NOT_FOUND,
        )

    if isinstance(exc, ValidationError):
        return error_response(
            code="VALIDATION_ERROR",
            message="Validation failed",
            details=serializer_errors_to_details(response.data),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, ParseError):
        return error_response(
            code="INVALID_JSON",
            message="Malformed request payload",
            details=[{"field": "body", "issue": str(exc.detail)}],
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, MethodNotAllowed):
        return error_response(
            code="METHOD_NOT_ALLOWED",
            message=str(exc.detail),
            details=[],
            status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    if isinstance(exc, APIException):
        raw_code = getattr(exc, "default_code", "error")
        code = str(raw_code).upper()
        details = serializer_errors_to_details(response.data)
        message = str(exc.detail) if not isinstance(exc.detail, (dict, list)) else "Request failed"
        return error_response(
            code=code,
            message=message,
            details=details,
            status_code=response.status_code,
        )

    return error_response(
        code="ERROR",
        message="Request failed",
        details=serializer_errors_to_details(response.data),
        status_code=response.status_code,
    )
