from django.core.validators import validate_email as django_validate_email
from rest_framework import serializers

from core.exceptions import ConflictError

from .models import User


class UserSerializer(serializers.ModelSerializer):
    """Serializer for creating and retrieving User resources."""

    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "first_name",
            "last_name",
            "full_name",
            "email",
            "phone",
            "created_at",
        ]
        read_only_fields = ["id", "full_name", "created_at"]

    def get_full_name(self, obj: User) -> str:
        return f"{obj.first_name} {obj.last_name}".strip()

    def to_internal_value(self, data):
        if isinstance(data, dict):
            mutable = dict(data)
            if isinstance(mutable.get("email"), str):
                mutable["email"] = mutable["email"].strip().lower()
            if isinstance(mutable.get("phone"), str):
                mutable["phone"] = mutable["phone"].strip()
            if isinstance(mutable.get("first_name"), str):
                mutable["first_name"] = mutable["first_name"].strip()
            if isinstance(mutable.get("last_name"), str):
                mutable["last_name"] = mutable["last_name"].strip()
            data = mutable
        return super().to_internal_value(data)

    def validate_first_name(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("First name cannot be blank.")
        return value.strip()

    def validate_last_name(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("Last name cannot be blank.")
        return value.strip()

    def validate_email(self, value: str) -> str:
        cleaned = value.strip().lower()
        django_validate_email(cleaned)
        qs = User.objects.filter(email__iexact=cleaned)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ConflictError("A user with this email already exists.")
        return cleaned

    def validate_phone(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Phone number cannot be blank.")
        if len(cleaned) > 15:
            raise serializers.ValidationError("Phone number must be at most 15 characters.")
        qs = User.objects.filter(phone=cleaned)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ConflictError("A user with this phone number already exists.")
        return cleaned
