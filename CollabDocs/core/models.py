import uuid

from django.db import models


class IdempotencyRecord(models.Model):
    """Persistent PostgreSQL-backed idempotency state for mutating API requests."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    idempotency_key = models.CharField(max_length=255)
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=512)
    request_hash = models.CharField(max_length=64)
    status_code = models.PositiveIntegerField(null=True, blank=True)
    response_body = models.JSONField(null=True, blank=True)
    is_completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["idempotency_key", "method", "path"],
                name="unique_idempotency_key_method_path",
            )
        ]
        indexes = [
            models.Index(fields=["idempotency_key"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.method} {self.path} [{self.idempotency_key}]"
