import re
from datetime import date, datetime
from typing import Any

from rest_framework import serializers

from .models import Task

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class NonEmptyStringField(serializers.CharField):
    """Strict string field that rejects non-strings and whitespace-only values."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("trim_whitespace", False)
        kwargs.setdefault("allow_blank", False)
        kwargs.setdefault("allow_null", False)
        super().__init__(**kwargs)

    def to_internal_value(self, data: Any) -> str:
        if not isinstance(data, str):
            raise serializers.ValidationError("must be a non-empty string")
        cleaned = data.strip()
        if not cleaned:
            raise serializers.ValidationError("must not be empty")
        if self.max_length is not None and len(cleaned) > self.max_length:
            raise serializers.ValidationError(
                f"must be at most {self.max_length} characters"
            )
        return cleaned


class StrictBooleanField(serializers.Field):
    """Boolean field accepting strictly JSON true/false (rejects strings, ints, null)."""

    default_error_messages = {
        "null": "must be a boolean (true or false)",
        "required": "this field is required",
    }

    def to_internal_value(self, data: Any) -> bool:
        if not isinstance(data, bool):
            raise serializers.ValidationError("must be a boolean (true or false)")
        return data

    def to_representation(self, value: Any) -> bool:
        return bool(value)


class StrictDateField(serializers.DateField):
    """Date field accepting strictly null or a real calendar YYYY-MM-DD date string."""

    def to_internal_value(self, value: Any) -> date:
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if not isinstance(value, str) or not ISO_DATE_RE.match(value):
            raise serializers.ValidationError(
                "must be a valid calendar date in YYYY-MM-DD format"
            )
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise serializers.ValidationError(
                "must be a valid calendar date in YYYY-MM-DD format"
            ) from exc


class StrictChoiceField(serializers.ChoiceField):
    """ChoiceField rejecting non-string values and invalid choices."""

    def to_internal_value(self, data: Any) -> str:
        if not isinstance(data, str) or data not in self.choices:
            allowed = ", ".join(str(c) for c in self.choices)
            raise serializers.ValidationError(f"must be one of: {allowed}")
        return data


class OptionalRecurrenceField(serializers.CharField):
    """Optional string field for recurrence cadence; blank normalizes to None."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("max_length", 50)
        kwargs.setdefault("required", False)
        kwargs.setdefault("allow_null", True)
        kwargs.setdefault("allow_blank", True)
        super().__init__(**kwargs)

    def to_internal_value(self, data: Any) -> str | None:
        if not isinstance(data, str):
            raise serializers.ValidationError("must be a string or null")
        cleaned = data.strip()
        if not cleaned:
            return None
        if self.max_length is not None and len(cleaned) > self.max_length:
            raise serializers.ValidationError(
                f"must be at most {self.max_length} characters"
            )
        return cleaned


class SubtaskSummarySerializer(serializers.ModelSerializer):
    """Read-only nested representation of subtasks (single nesting level)."""

    class Meta:
        model = Task
        fields = [
            "id",
            "title",
            "description",
            "completed",
            "due_date",
            "priority",
            "recurrence",
            "parent",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class TaskSerializer(serializers.ModelSerializer):
    """Primary serializer for Task CRUD, nested subtasks, and AI output validation."""

    title = NonEmptyStringField(max_length=255)
    description = NonEmptyStringField()
    completed = StrictBooleanField(required=False, default=False)
    due_date = StrictDateField(required=False, allow_null=True, default=None)
    priority = StrictChoiceField(
        choices=Task.PRIORITY_CHOICES,
        required=False,
        default=Task.PRIORITY_MEDIUM,
    )
    recurrence = OptionalRecurrenceField(required=False, allow_null=True, default=None)
    parent = serializers.PrimaryKeyRelatedField(
        queryset=Task.objects.all(),
        required=False,
        allow_null=True,
    )
    subtasks = SubtaskSummarySerializer(many=True, read_only=True)

    class Meta:
        model = Task
        fields = [
            "id",
            "title",
            "description",
            "completed",
            "due_date",
            "priority",
            "recurrence",
            "parent",
            "subtasks",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "subtasks", "created_at", "updated_at"]

    def validate_parent(self, value: Task | None) -> Task | None:
        if value is None:
            return None
        if value.parent_id is not None:
            raise serializers.ValidationError("cannot create a subtask of a subtask")
        if self.instance is not None:
            if value.pk == self.instance.pk:
                raise serializers.ValidationError("a task cannot be its own parent")
            if self.instance.subtasks.exists():
                raise serializers.ValidationError(
                    "a task that already has subtasks cannot become a subtask"
                )
        return value


class FromTextInputSerializer(serializers.Serializer):
    """Validates input payload for POST /api/tasks/from-text/."""

    text = NonEmptyStringField()
    use_llm = StrictBooleanField(required=False, default=False)
