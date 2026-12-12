from django.contrib import admin

from .models import Document, DocumentVersion


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "workspace", "status", "created_by", "updated_at")
    list_filter = ("status", "workspace")
    search_fields = ("title", "content")


@admin.register(DocumentVersion)
class DocumentVersionAdmin(admin.ModelAdmin):
    list_display = ("id", "document", "version_number", "saved_by", "saved_at")
    list_filter = ("document",)
