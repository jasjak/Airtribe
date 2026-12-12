from collections import defaultdict

from rest_framework import status, viewsets
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from core.exceptions import parse_uuid
from documents.models import Document

from .models import Comment
from .serializers import CommentSerializer


class CommentViewSet(viewsets.ModelViewSet):
    """ViewSet for creating threaded comments/replies and listing comments per document."""

    serializer_class = CommentSerializer

    def get_queryset(self):
        return (
            Comment.objects.select_related("author", "document", "parent")
            .prefetch_related("replies")
            .order_by("created_at")
        )

    def list(self, request: Request, *args, **kwargs) -> Response:
        document_param = request.query_params.get("document")
        if not document_param or not document_param.strip():
            raise ValidationError(
                {"document": "The 'document' query parameter is required."}
            )

        document_uuid = parse_uuid(document_param.strip(), field_name="document")
        if not Document.objects.filter(pk=document_uuid).exists():
            raise NotFound(f"Document with ID '{document_uuid}' not found.")

        all_comments = list(
            Comment.objects.filter(document_id=document_uuid)
            .select_related("author", "document", "parent")
            .prefetch_related("replies")
            .order_by("created_at")
        )

        replies_by_parent = defaultdict(list)
        top_level_comments = []
        for comment in all_comments:
            if comment.parent_id is None:
                top_level_comments.append(comment)
            else:
                replies_by_parent[comment.parent_id].append(comment)

        serializer = self.get_serializer(
            top_level_comments,
            many=True,
            context={"request": request, "replies_by_parent": replies_by_parent},
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
