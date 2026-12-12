from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from audit.views import AuditLogViewSet
from comments.views import CommentViewSet
from documents.views import DocumentViewSet
from tags.views import TagViewSet
from users.views import UserViewSet
from workspaces.views import WorkspaceViewSet

router = DefaultRouter()
router.register(r"users", UserViewSet, basename="user")
router.register(r"workspaces", WorkspaceViewSet, basename="workspace")
router.register(r"documents", DocumentViewSet, basename="document")
router.register(r"comments", CommentViewSet, basename="comment")
router.register(r"tags", TagViewSet, basename="tag")
router.register(r"audit-logs", AuditLogViewSet, basename="audit-log")


def custom_404(request, exception=None):
    return JsonResponse({"error": "Endpoint not found."}, status=404)


def custom_500(request):
    return JsonResponse({"error": "Internal server error."}, status=500)


handler404 = custom_404
handler500 = custom_500

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include(router.urls)),
]
