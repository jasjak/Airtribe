from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("id", "action", "model_name", "object_id", "actor", "timestamp")
    list_filter = ("action", "model_name")
    search_fields = ("object_id", "actor__email")
