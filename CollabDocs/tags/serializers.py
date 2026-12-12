from rest_framework import serializers

from core.exceptions import ConflictError

from .models import Tag


class TagSerializer(serializers.ModelSerializer):
    """Serializer for creating and listing Tag entities."""

    class Meta:
        model = Tag
        fields = ["id", "name"]
        read_only_fields = ["id"]
        validators = []

    def to_internal_value(self, data):
        if isinstance(data, dict) and isinstance(data.get("name"), str):
            mutable = dict(data)
            mutable["name"] = mutable["name"].strip()
            data = mutable
        return super().to_internal_value(data)

    def validate_name(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Tag name cannot be blank.")
        if len(cleaned) > 100:
            raise serializers.ValidationError("Tag name must be at most 100 characters.")
        qs = Tag.objects.filter(name__iexact=cleaned)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ConflictError("A tag with this name already exists.")
        return cleaned
