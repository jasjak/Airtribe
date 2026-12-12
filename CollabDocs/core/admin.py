from django.contrib import admin

from .models import IdempotencyRecord


@admin.register(IdempotencyRecord)
class IdempotencyRecordAdmin(admin.ModelAdmin):
    list_display = ("idempotency_key", "method", "path", "is_completed", "status_code", "created_at")
    list_filter = ("method", "is_completed")
    search_fields = ("idempotency_key", "path")
