from django.db import transaction
from rest_framework import serializers

from users.models import User
from users.serializers import UserSerializer

from .models import Document, DocumentVersion


class DocumentVersionSerializer(serializers.ModelSerializer):
    """Serializer for immutable DocumentVersion snapshots."""

    saved_by_detail = UserSerializer(source="saved_by", read_only=True)

    class Meta:
        model = DocumentVersion
        fields = [
            "id",
            "document",
            "version_number",
            "content",
            "saved_by",
            "saved_by_detail",
            "saved_at",
        ]
        read_only_fields = fields


class DocumentSerializer(serializers.ModelSerializer):
    """Serializer for Document CRUD with atomic versioning and tag display."""

    created_by_detail = UserSerializer(source="created_by", read_only=True)
    version_count = serializers.SerializerMethodField()
    tags = serializers.SerializerMethodField()
    saved_by = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(),
        write_only=True,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Document
        fields = [
            "id",
            "title",
            "content",
            "workspace",
            "created_by",
            "created_by_detail",
            "saved_by",
            "status",
            "version_count",
            "tags",
            "updated_at",
        ]
        read_only_fields = ["id", "created_by_detail", "version_count", "tags", "updated_at"]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if self.instance is not None:
            self.fields["workspace"].required = False
            self.fields["title"].required = False
            self.fields["content"].required = False

    def to_internal_value(self, data):
        if isinstance(data, dict) and "updated_by" in data and "saved_by" not in data:
            mutable = dict(data)
            mutable["saved_by"] = mutable["updated_by"]
            data = mutable
        return super().to_internal_value(data)

    def get_version_count(self, obj: Document) -> int:
        prefetched = getattr(obj, "_prefetched_objects_cache", {})
        if "versions" in prefetched:
            return len(prefetched["versions"])
        annotated = getattr(obj, "version_count", None)
        if annotated is not None:
            return int(annotated)
        return obj.versions.count()

    def get_tags(self, obj: Document) -> list[dict]:
        return [{"id": str(tag.id), "name": tag.name} for tag in obj.tags.all()]

    def validate_title(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Document title cannot be blank.")
        return cleaned

    def validate_content(self, value: str) -> str:
        if not value or not value.strip():
            raise serializers.ValidationError("Document content cannot be blank.")
        return value

    def validate_status(self, value: str) -> str:
        if value not in Document.Status.values:
            raise serializers.ValidationError(
                f"Invalid status '{value}'. Allowed values: {', '.join(Document.Status.values)}."
            )
        return value

    def validate(self, attrs: dict) -> dict:
        if self.instance is not None and not attrs:
            raise serializers.ValidationError(
                "At least one updatable field (title, content, status, workspace) must be provided."
            )
        workspace = attrs.get("workspace")
        if workspace is not None and not workspace.is_active:
            raise serializers.ValidationError(
                {"workspace": "Cannot create or move documents in an inactive workspace."}
            )
        return attrs

    def create(self, validated_data: dict) -> Document:
        saved_by = validated_data.pop("saved_by", None)
        with transaction.atomic():
            doc = Document(**validated_data)
            if saved_by is not None:
                doc._audit_actor = saved_by
            doc.save(saved_by=saved_by)
            return doc

    def update(self, instance: Document, validated_data: dict) -> Document:
        saved_by = validated_data.pop("saved_by", None)
        with transaction.atomic():
            locked_doc = Document.objects.select_for_update().get(pk=instance.pk)
            for attr, value in validated_data.items():
                setattr(locked_doc, attr, value)
            acting_user = saved_by or locked_doc.created_by
            locked_doc._audit_actor = acting_user
            locked_doc.save(saved_by=acting_user)
            return locked_doc
