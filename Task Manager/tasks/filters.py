import django_filters

from .models import Task


class TaskFilter(django_filters.FilterSet):
    """FilterSet for indexed filtering on completed, priority, due_date, and parent."""

    completed = django_filters.BooleanFilter(field_name="completed")
    priority = django_filters.ChoiceFilter(field_name="priority", choices=Task.PRIORITY_CHOICES)
    due_date = django_filters.DateFilter(field_name="due_date")
    parent = django_filters.NumberFilter(field_name="parent_id")

    class Meta:
        model = Task
        fields = ["completed", "priority", "due_date", "parent"]
