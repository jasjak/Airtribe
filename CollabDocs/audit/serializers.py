from rest_framework import serializers

from users.serializers import UserSerializer

from .models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    """Serializer for AuditLog records with nested actor details."""

    actor_detail = UserSerializer(source="actor", read_only=True)

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "actor",
            "actor_detail",
            "action",
            "model_name",
            "object_id",
            "timestamp",
        ]
        read_only_fields = fields
