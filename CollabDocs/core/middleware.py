import hashlib
import json
import time
from typing import Any, Callable

from django.db import IntegrityError, transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone

from .models import IdempotencyRecord


class RequestLoggingMiddleware:
    """Log every HTTP request with method, path, status code, and elapsed ms."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        start = time.perf_counter()
        response = self.get_response(request)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        print(f"[{request.method}] [{request.path}] [{response.status_code}] [{elapsed_ms:.2f}]ms")
        return response


class IdempotencyMiddleware:
    """PostgreSQL-backed, concurrency-safe Idempotency-Key enforcement for mutating requests."""

    MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH"})
    MAX_KEY_LENGTH = 255

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    @staticmethod
    def _normalize_path(path: str) -> str:
        return path.rstrip("/") or "/"

    @staticmethod
    def _compute_request_hash(method: str, path: str, raw_body: bytes) -> str:
        if not raw_body:
            canonical_body: Any = {}
        else:
            try:
                canonical_body = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                canonical_body = raw_body.decode("utf-8", errors="replace")

        canonical_payload = json.dumps(
            {"method": method, "path": path, "body": canonical_body},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _parse_response_body(response: HttpResponse) -> Any:
        if not getattr(response, "content", b""):
            return None
        try:
            return json.loads(response.content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return response.content.decode("utf-8", errors="replace")

    @staticmethod
    def _build_replay_response(record: IdempotencyRecord) -> HttpResponse:
        if record.response_body is None:
            replayed: HttpResponse = HttpResponse(status=record.status_code or 200)
        elif isinstance(record.response_body, (dict, list)):
            replayed = JsonResponse(
                record.response_body,
                status=record.status_code or 200,
                safe=False,
            )
        else:
            replayed = HttpResponse(
                str(record.response_body),
                status=record.status_code or 200,
            )
        replayed["X-Idempotent-Replayed"] = "true"
        return replayed

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.method not in self.MUTATING_METHODS:
            return self.get_response(request)

        if "Idempotency-Key" not in request.headers:
            return self.get_response(request)

        raw_key = request.headers.get("Idempotency-Key", "")
        key = raw_key.strip() if isinstance(raw_key, str) else ""
        if not key or len(key) > self.MAX_KEY_LENGTH:
            return JsonResponse(
                {
                    "error": (
                        "Idempotency-Key header must be a non-empty string "
                        f"with at most {self.MAX_KEY_LENGTH} characters."
                    )
                },
                status=400,
            )

        method = request.method.upper()
        normalized_path = self._normalize_path(request.path)
        request_hash = self._compute_request_hash(method, normalized_path, request.body)

        with transaction.atomic():
            other_endpoint = (
                IdempotencyRecord.objects.select_for_update()
                .filter(idempotency_key=key)
                .exclude(method=method, path=normalized_path)
                .first()
            )
            if other_endpoint is not None:
                return JsonResponse(
                    {
                        "error": (
                            "Idempotency-Key was already used with a different "
                            "HTTP method or endpoint path."
                        )
                    },
                    status=409,
                )

            try:
                with transaction.atomic():
                    record, created = (
                        IdempotencyRecord.objects.select_for_update().get_or_create(
                            idempotency_key=key,
                            method=method,
                            path=normalized_path,
                            defaults={
                                "request_hash": request_hash,
                                "is_completed": False,
                            },
                        )
                    )
            except IntegrityError:
                record = IdempotencyRecord.objects.select_for_update().get(
                    idempotency_key=key,
                    method=method,
                    path=normalized_path,
                )
                created = False

            if not created:
                if record.request_hash != request_hash:
                    return JsonResponse(
                        {
                            "error": (
                                "Idempotency-Key was already used with a different "
                                "request payload."
                            )
                        },
                        status=409,
                    )
                if not record.is_completed:
                    return JsonResponse(
                        {
                            "error": (
                                "A request with this Idempotency-Key is currently "
                                "in progress. Please retry shortly."
                            )
                        },
                        status=409,
                    )
                return self._build_replay_response(record)

        try:
            with transaction.atomic():
                response = self.get_response(request)
        except Exception:
            IdempotencyRecord.objects.filter(pk=record.pk, is_completed=False).delete()
            raise

        if response.status_code >= 500:
            IdempotencyRecord.objects.filter(pk=record.pk, is_completed=False).delete()
            return response

        parsed_body = self._parse_response_body(response)
        IdempotencyRecord.objects.filter(pk=record.pk).update(
            status_code=response.status_code,
            response_body=parsed_body,
            is_completed=True,
            updated_at=timezone.now(),
        )
        return response
