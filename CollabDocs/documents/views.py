import uuid

from django.db import transaction
from django.db.models import Count, Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from core.exceptions import parse_uuid

from .models import Document, DocumentVersion
from .serializers import DocumentSerializer, DocumentVersionSerializer


def _extract_tag_inputs(data: dict) -> tuple[list[str], list[str]]:
    """Return (explicit_uuid_items, generic_or_name_items) from flexible tag payloads."""
    if not isinstance(data, dict):
        raise ValidationError({"tags": "Request body must be a JSON object."})

    explicit_ids: list[str] = []
    generic_items: list[str] = []

    if "tag_ids" in data:
        raw = data["tag_ids"]
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            raise ValidationError({"tag_ids": "tag_ids must be a list of tag UUID strings."})
        explicit_ids.extend(raw)

    if "tag_id" in data:
        if not isinstance(data["tag_id"], str):
            raise ValidationError({"tag_id": "tag_id must be a UUID string."})
        explicit_ids.append(data["tag_id"])

    if "tag_names" in data:
        raw = data["tag_names"]
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            raise ValidationError({"tag_names": "tag_names must be a list of tag name strings."})
        generic_items.extend(raw)

    if "tags" in data:
        raw = data["tags"]
        if isinstance(raw, list):
            if not all(isinstance(item, str) for item in raw):
                raise ValidationError({"tags": "Every entry in tags must be a string."})
            generic_items.extend(raw)
        elif isinstance(raw, str):
            generic_items.append(raw)
        else:
            raise ValidationError({"tags": "tags must be a tag name/UUID string or a list of strings."})

    for single_key in ("tag", "name"):
        if single_key in data and data[single_key] is not None:
            if not isinstance(data[single_key], str):
                raise ValidationError({single_key: f"{single_key} must be a string."})
            generic_items.append(data[single_key])

    if not explicit_ids and not generic_items:
        raise ValidationError(
            {"tags": "Provide at least one tag ID or tag name via 'tags', 'tag_ids', or 'tag_names'."}
        )

    return explicit_ids, generic_items


class DocumentViewSet(viewsets.ModelViewSet):
    """ViewSet for documents, atomic versioning, filtering, stats, and tagging."""

    serializer_class = DocumentSerializer

    def get_queryset(self):
        queryset = (
            Document.objects.select_related("workspace", "created_by")
            .prefetch_related("tags", "versions")
            .order_by("-updated_at")
        )
        if self.action != "list":
            return queryset

        params = self.request.query_params

        workspace_param = params.get("workspace")
        if workspace_param:
            workspace_uuid = parse_uuid(workspace_param, field_name="workspace")
            queryset = queryset.filter(workspace_id=workspace_uuid)

        status_param = params.get("status")
        if status_param:
            cleaned_status = status_param.strip().lower()
            if cleaned_status not in Document.Status.values:
                raise ValidationError(
                    {
                        "status": (
                            f"Invalid status '{status_param}'. "
                            f"Allowed values: {', '.join(Document.Status.values)}."
                        )
                    }
                )
            queryset = queryset.filter(status=cleaned_status)

        tag_param = params.get("tag")
        if tag_param and tag_param.strip():
            queryset = queryset.filter(tags__name__iexact=tag_param.strip())

        search_param = params.get("search") or params.get("q")
        if search_param and search_param.strip():
            term = search_param.strip()
            queryset = queryset.filter(Q(title__icontains=term) | Q(content__icontains=term))

        title_param = params.get("title")
        if title_param and title_param.strip():
            queryset = queryset.filter(Q(title__icontains=title_param.strip()))

        return queryset.distinct()

    def create(self, request: Request, *args, **kwargs) -> Response:
        with transaction.atomic():
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            doc = serializer.save()
            refetched = self.get_queryset().get(pk=doc.pk)
            return Response(self.get_serializer(refetched).data, status=status.HTTP_201_CREATED)

    def update(self, request: Request, *args, **kwargs) -> Response:
        partial = kwargs.pop("partial", False)
        with transaction.atomic():
            pk_uuid = parse_uuid(kwargs.get(self.lookup_field, ""), field_name="id")
            try:
                instance = Document.objects.select_for_update().get(pk=pk_uuid)
            except Document.DoesNotExist as exc:
                raise NotFound("Document not found.") from exc

            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            doc = serializer.save()
            refetched = self.get_queryset().get(pk=doc.pk)
            return Response(self.get_serializer(refetched).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["get"], url_path="versions")
    def versions(self, request: Request, pk=None) -> Response:
        document = self.get_object()
        versions_qs = (
            DocumentVersion.objects.filter(document=document)
            .select_related("saved_by", "document")
            .order_by("version_number")
        )
        serializer = DocumentVersionSerializer(versions_qs, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["get"], url_path="stats")
    def stats(self, request: Request, pk=None) -> Response:
        from comments.models import Comment

        doc_base = self.get_object()
        doc_annotated = (
            Document.objects.filter(pk=doc_base.pk)
            .annotate(
                version_count=Count("versions", distinct=True),
                comment_count=Count("comments", distinct=True),
            )
            .get()
        )
        version_agg = DocumentVersion.objects.filter(document=doc_annotated).aggregate(
            total_versions=Count("id")
        )
        comment_agg = Comment.objects.filter(document=doc_annotated).aggregate(
            total_comments=Count("id")
        )

        contributor_ids = set(
            DocumentVersion.objects.filter(
                document=doc_annotated,
                saved_by__isnull=False,
            ).values_list("saved_by_id", flat=True)
        )
        if doc_annotated.created_by_id is not None:
            contributor_ids.add(doc_annotated.created_by_id)

        return Response(
            {
                "document_id": str(doc_annotated.id),
                "title": doc_annotated.title,
                "status": doc_annotated.status,
                "version_count": version_agg["total_versions"],
                "comment_count": comment_agg["total_comments"],
                "contributor_count": len(contributor_ids),
                "contributor_ids": sorted(str(uid) for uid in contributor_ids),
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="tags")
    def tags(self, request: Request, pk=None) -> Response:
        from tags.models import Tag

        document = self.get_object()
        explicit_ids, generic_items = _extract_tag_inputs(request.data)

        resolved_tags: list[Tag] = []

        for raw_id in explicit_ids:
            tag_uuid = parse_uuid(raw_id, field_name="tag_ids")
            tag = Tag.objects.filter(pk=tag_uuid).first()
            if tag is None:
                raise NotFound(f"Tag with ID '{tag_uuid}' not found.")
            resolved_tags.append(tag)

        for raw_item in generic_items:
            cleaned = raw_item.strip()
            if not cleaned:
                raise ValidationError({"tags": "Tag name cannot be blank."})
            try:
                tag_uuid = uuid.UUID(cleaned)
            except ValueError:
                if len(cleaned) > 100:
                    raise ValidationError(
                        {"tags": f"Tag name '{cleaned}' exceeds maximum length of 100 characters."}
                    )
                existing = Tag.objects.filter(name__iexact=cleaned).first()
                if existing is not None:
                    resolved_tags.append(existing)
                else:
                    tag, _ = Tag.objects.get_or_create(name=cleaned)
                    resolved_tags.append(tag)
            else:
                tag = Tag.objects.filter(pk=tag_uuid).first()
                if tag is None:
                    raise NotFound(f"Tag with ID '{tag_uuid}' not found.")
                resolved_tags.append(tag)

        with transaction.atomic():
            document.tags.add(*resolved_tags)

        attached_tags = [
            {"id": str(t.id), "name": t.name}
            for t in document.tags.all().order_by("name")
        ]
        return Response(
            {
                "document_id": str(document.id),
                "tags": attached_tags,
            },
            status=status.HTTP_200_OK,
        )
