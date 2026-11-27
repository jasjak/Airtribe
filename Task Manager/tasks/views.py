from django.db import DataError, transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from . import ai
from .errors import error_response, serializer_errors_to_details
from .filters import TaskFilter
from .idempotency import run_idempotent
from .models import Task
from .serializers import FromTextInputSerializer, TaskSerializer


class TaskViewSet(viewsets.ModelViewSet):
    """REST API ViewSet for tasks, natural-language creation, subtasks, and breakdowns."""

    queryset = Task.objects.select_related("parent").prefetch_related("subtasks").all()
    serializer_class = TaskSerializer
    filterset_class = TaskFilter
    search_fields = ["title", "description"]
    ordering_fields = ["created_at", "due_date", "priority", "id"]
    ordering = ["-created_at", "-id"]

    def _get_task_or_error(self, pk: str | int) -> tuple[Task | None, Response | None]:
        """Fetch a task by primary key or return a standardized 404 Response."""
        try:
            task = self.get_queryset().get(pk=pk)
            return task, None
        except (Task.DoesNotExist, ValueError, TypeError, DataError):
            return None, error_response(
                code="NOT_FOUND",
                message="Task not found",
                details=[{"field": "id", "issue": f"Task with id '{pk}' was not found"}],
                status_code=status.HTTP_404_NOT_FOUND,
            )

    def create(self, request: Request, *args, **kwargs) -> Response:
        def _handle_create() -> Response:
            serializer = self.get_serializer(data=request.data)
            if not serializer.is_valid():
                return error_response(
                    code="VALIDATION_ERROR",
                    message="Validation failed",
                    details=serializer_errors_to_details(serializer.errors),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return run_idempotent(request, _handle_create)

    def retrieve(self, request: Request, pk=None, *args, **kwargs) -> Response:
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err
        serializer = self.get_serializer(task)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def update(self, request: Request, pk=None, *args, **kwargs) -> Response:
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err
        serializer = self.get_serializer(task, data=request.data, partial=False)
        if not serializer.is_valid():
            return error_response(
                code="VALIDATION_ERROR",
                message="Validation failed",
                details=serializer_errors_to_details(serializer.errors),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def partial_update(self, request: Request, pk=None, *args, **kwargs) -> Response:
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err
        serializer = self.get_serializer(task, data=request.data, partial=True)
        if not serializer.is_valid():
            return error_response(
                code="VALIDATION_ERROR",
                message="Validation failed",
                details=serializer_errors_to_details(serializer.errors),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def destroy(self, request: Request, pk=None, *args, **kwargs) -> Response:
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err
        task.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["post"], url_path="from-text")
    def from_text(self, request: Request) -> Response:
        def _handle_from_text() -> Response:
            input_serializer = FromTextInputSerializer(data=request.data)
            if not input_serializer.is_valid():
                return error_response(
                    code="VALIDATION_ERROR",
                    message="Validation failed",
                    details=serializer_errors_to_details(input_serializer.errors),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            text = input_serializer.validated_data["text"]
            use_llm = input_serializer.validated_data.get("use_llm", False)

            try:
                if use_llm:
                    parsed = ai.parse_task_text(text, use_llm=True)
                else:
                    parsed = ai.parse_task_text(text)
            except ai.LLMUnavailableError as exc:
                return error_response(
                    code="LLM_UNAVAILABLE",
                    message=str(exc),
                    details=[{"field": "LLM_API_KEY", "issue": "missing or empty"}],
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            except Exception as exc:
                return error_response(
                    code="AI_PARSER_ERROR",
                    message="Failed to parse natural-language task text",
                    details=[{"field": "text", "issue": str(exc)}],
                    status_code=status.HTTP_502_BAD_GATEWAY,
                )

            if not isinstance(parsed, dict):
                return error_response(
                    code="AI_OUTPUT_INVALID",
                    message="Parser returned an invalid payload structure",
                    details=[{"field": "parser", "issue": "expected a JSON object"}],
                    status_code=status.HTTP_502_BAD_GATEWAY,
                )

            task_serializer = TaskSerializer(data=parsed)
            if not task_serializer.is_valid():
                return error_response(
                    code="AI_OUTPUT_INVALID",
                    message="Parsed task output failed validation; no task was created",
                    details=serializer_errors_to_details(task_serializer.errors),
                    status_code=status.HTTP_502_BAD_GATEWAY,
                )

            task_serializer.save()
            return Response(task_serializer.data, status=status.HTTP_201_CREATED)

        return run_idempotent(request, _handle_from_text)

    @action(detail=True, methods=["get", "post"], url_path="subtasks")
    def subtasks(self, request: Request, pk=None) -> Response:
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err

        if request.method == "GET":
            subtasks_qs = (
                task.subtasks.select_related("parent")
                .prefetch_related("subtasks")
                .order_by("created_at", "id")
            )
            serializer = self.get_serializer(subtasks_qs, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)

        if task.parent_id is not None:
            return error_response(
                code="SUBTASK_DEPTH_EXCEEDED",
                message="Cannot add a subtask to a task that is already a subtask",
                details=[
                    {
                        "field": "parent",
                        "issue": "nested subtasks deeper than one level are not allowed",
                    }
                ],
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        payload = (
            {**request.data, "parent": task.pk}
            if isinstance(request.data, dict)
            else request.data
        )
        serializer = self.get_serializer(data=payload)
        if not serializer.is_valid():
            return error_response(
                code="VALIDATION_ERROR",
                message="Validation failed",
                details=serializer_errors_to_details(serializer.errors),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="breakdown")
    def breakdown(self, request: Request, pk=None) -> Response:
        def _handle_breakdown() -> Response:
            task, err = self._get_task_or_error(pk)
            if err is not None:
                return err

            if task.parent_id is not None:
                return error_response(
                    code="SUBTASK_DEPTH_EXCEEDED",
                    message="Cannot break down a task that is already a subtask",
                    details=[
                        {
                            "field": "parent",
                            "issue": "nested subtasks deeper than one level are not allowed",
                        }
                    ],
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            try:
                raw_items = ai.break_down_task(task)
            except Exception as exc:
                return error_response(
                    code="AI_BREAKDOWN_ERROR",
                    message="Failed to break down task into subtasks",
                    details=[{"field": "breakdown", "issue": str(exc)}],
                    status_code=status.HTTP_502_BAD_GATEWAY,
                )

            if not isinstance(raw_items, list) or not raw_items:
                return error_response(
                    code="AI_OUTPUT_INVALID",
                    message="Breakdown generator returned an empty or invalid list",
                    details=[
                        {"field": "subtasks", "issue": "expected a non-empty list of objects"}
                    ],
                    status_code=status.HTTP_502_BAD_GATEWAY,
                )

            validated_serializers: list[TaskSerializer] = []
            validation_details: list[dict[str, str]] = []

            for index, item in enumerate(raw_items):
                if not isinstance(item, dict):
                    validation_details.append(
                        {"field": f"subtasks[{index}]", "issue": "must be an object"}
                    )
                    continue
                item_payload = {**item, "parent": task.pk}
                item_serializer = TaskSerializer(data=item_payload)
                if not item_serializer.is_valid():
                    for detail in serializer_errors_to_details(item_serializer.errors):
                        validation_details.append(
                            {
                                "field": f"subtasks[{index}].{detail['field']}",
                                "issue": detail["issue"],
                            }
                        )
                else:
                    validated_serializers.append(item_serializer)

            if validation_details:
                return error_response(
                    code="AI_OUTPUT_INVALID",
                    message="Generated breakdown items failed validation; no subtasks were created",
                    details=validation_details,
                    status_code=status.HTTP_502_BAD_GATEWAY,
                )

            with transaction.atomic():
                for item_serializer in validated_serializers:
                    item_serializer.save()

            return Response(
                {
                    "parent_id": task.id,
                    "subtasks": [s.data for s in validated_serializers],
                },
                status=status.HTTP_201_CREATED,
            )

        return run_idempotent(request, _handle_breakdown)
