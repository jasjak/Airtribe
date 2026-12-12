from django.db import IntegrityError, transaction
from rest_framework import serializers

from core.exceptions import ConflictError
from users.serializers import UserSerializer

from .models import Workspace, WorkspaceMember


class WorkspaceSerializer(serializers.ModelSerializer):
    """Serializer for Workspace creation and retrieval with member count."""

    owner_detail = UserSerializer(source="owner", read_only=True)
    member_count = serializers.SerializerMethodField()

    class Meta:
        model = Workspace
        fields = [
            "id",
            "name",
            "owner",
            "owner_detail",
            "is_active",
            "member_count",
            "created_at",
        ]
        read_only_fields = ["id", "owner_detail", "member_count", "created_at"]

    def get_member_count(self, obj: Workspace) -> int:
        annotated = getattr(obj, "member_count", None)
        if annotated is not None:
            return int(annotated)
        return obj.memberships.count()

    def validate_name(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Workspace name cannot be blank.")
        return cleaned

    def create(self, validated_data: dict) -> Workspace:
        with transaction.atomic():
            return Workspace.objects.create(**validated_data)


class WorkspaceMemberSerializer(serializers.ModelSerializer):
    """Serializer for managing WorkspaceMember entries and roles."""

    user_detail = UserSerializer(source="user", read_only=True)

    class Meta:
        model = WorkspaceMember
        fields = [
            "id",
            "workspace",
            "user",
            "user_detail",
            "role",
            "joined_at",
        ]
        read_only_fields = ["id", "workspace", "user_detail", "joined_at"]
        validators = []

    def validate_role(self, value: str) -> str:
        if value not in WorkspaceMember.Role.values:
            raise serializers.ValidationError(
                f"Invalid role '{value}'. Allowed values: {', '.join(WorkspaceMember.Role.values)}."
            )
        return value

    def validate(self, attrs: dict) -> dict:
        workspace = self.context.get("workspace") or attrs.get("workspace")
        if workspace is None:
            raise serializers.ValidationError({"workspace": "Workspace is required."})
        if not workspace.is_active:
            raise serializers.ValidationError(
                {"workspace": "Cannot add members to an inactive workspace."}
            )
        attrs["workspace"] = workspace
        return attrs

    def create(self, validated_data: dict) -> WorkspaceMember:
        try:
            with transaction.atomic():
                return WorkspaceMember.objects.create(**validated_data)
        except IntegrityError as exc:
            raise ConflictError("User is already a member of this workspace.") from exc
