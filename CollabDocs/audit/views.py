from datetime import datetime, time
from datetime import timezone as dt_timezone

from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError

from core.exceptions import parse_uuid

from .models import AuditLog
from .serializers import AuditLogSerializer


def _parse_bound_datetime(raw_value: str, param_name: str, is_end: bool = False) -> datetime:
    """Parse an ISO date or datetime string into an aware UTC datetime."""
    parsed_d = parse_date(raw_value)
    if parsed_d is not None:
        boundary_time = time.max if is_end else time.min
        return timezone.make_aware(datetime.combine(parsed_d, boundary_time), dt_timezone.utc)

    parsed_dt = parse_datetime(raw_value)
    if parsed_dt is not None:
        if timezone.is_naive(parsed_dt):
            return timezone.make_aware(parsed_dt, dt_timezone.utc)
        return parsed_dt

    raise ValidationError(
        {param_name: f"Invalid date/datetime format '{raw_value}'. Use ISO 8601 (e.g. YYYY-MM-DD)."}
    )


class AuditLogViewSet(viewsets.ModelViewSet):
    """Read-only ModelViewSet for querying AuditLog entries with actor and date range filters."""

    serializer_class = AuditLogSerializer
    http_method_names = ["get", "head", "options"]

    def get_queryset(self):
        queryset = AuditLog.objects.select_related("actor").order_by("-timestamp")
        params = self.request.query_params

        actor_param = params.get("actor")
        if actor_param is not None and actor_param != "":
            actor_uuid = parse_uuid(actor_param, field_name="actor")
            queryset = queryset.filter(actor_id=actor_uuid)

        start_param = params.get("start_date") or params.get("from") or params.get("date_from")
        if start_param:
            start_dt = _parse_bound_datetime(start_param, "start_date", is_end=False)
            queryset = queryset.filter(timestamp__gte=start_dt)

        end_param = params.get("end_date") or params.get("to") or params.get("date_to")
        if end_param:
            end_dt = _parse_bound_datetime(end_param, "end_date", is_end=True)
            queryset = queryset.filter(timestamp__lte=end_dt)

        action_param = params.get("action")
        if action_param:
            queryset = queryset.filter(action=action_param.strip())

        model_name_param = params.get("model_name")
        if model_name_param:
            queryset = queryset.filter(model_name=model_name_param.strip())

        object_id_param = params.get("object_id")
        if object_id_param:
            queryset = queryset.filter(object_id=object_id_param.strip())

        return queryset
