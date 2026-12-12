from django.db import transaction
from django.db.models import Count
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from .models import Workspace, WorkspaceMember
from .serializers import WorkspaceMemberSerializer, WorkspaceSerializer


class WorkspaceViewSet(viewsets.ModelViewSet):
    """ViewSet for workspaces, memberships, and workspace analytics summary."""

    serializer_class = WorkspaceSerializer

    def get_queryset(self):
        return (
            Workspace.objects.select_related("owner")
            .annotate(member_count=Count("memberships", distinct=True))
            .order_by("-created_at")
        )

    def create(self, request: Request, *args, **kwargs) -> Response:
        with transaction.atomic():
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            workspace = serializer.save()
            workspace_with_counts = self.get_queryset().get(pk=workspace.pk)
            output = self.get_serializer(workspace_with_counts)
            return Response(output.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get", "post"], url_path="members")
    def members(self, request: Request, pk=None) -> Response:
        workspace = self.get_object()

        if request.method == "GET":
            memberships = (
                WorkspaceMember.objects.filter(workspace=workspace)
                .select_related("user", "workspace")
                .order_by("joined_at")
            )
            serializer = WorkspaceMemberSerializer(memberships, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)

        serializer = WorkspaceMemberSerializer(
            data=request.data,
            context={"workspace": workspace},
        )
        serializer.is_valid(raise_exception=True)
        member = serializer.save()
        member_with_user = WorkspaceMember.objects.select_related("user", "workspace").get(
            pk=member.pk
        )
        return Response(
            WorkspaceMemberSerializer(member_with_user).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["get"], url_path="summary")
    def summary(self, request: Request, pk=None) -> Response:
        from comments.models import Comment

        workspace_base = self.get_object()
        workspace = (
            Workspace.objects.filter(pk=workspace_base.pk)
            .annotate(
                document_count=Count("documents", distinct=True),
                member_count=Count("memberships", distinct=True),
            )
            .get()
        )
        comment_agg = Comment.objects.filter(document__workspace=workspace).aggregate(
            total_comments=Count("id")
        )
        return Response(
            {
                "workspace_id": str(workspace.id),
                "name": workspace.name,
                "is_active": workspace.is_active,
                "document_count": workspace.document_count,
                "member_count": workspace.member_count,
                "total_comments": comment_agg["total_comments"],
            },
            status=status.HTTP_200_OK,
        )
