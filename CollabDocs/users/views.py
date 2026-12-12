from rest_framework import viewsets

from .models import User
from .serializers import UserSerializer


class UserViewSet(viewsets.ModelViewSet):
    """CRUD ViewSet for managing CollabDocs users."""

    queryset = User.objects.all().order_by("-created_at")
    serializer_class = UserSerializer
