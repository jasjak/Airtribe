from rest_framework import viewsets

from .models import Tag
from .serializers import TagSerializer


class TagViewSet(viewsets.ModelViewSet):
    """CRUD ViewSet for managing tags."""

    queryset = Tag.objects.prefetch_related("documents").order_by("name")
    serializer_class = TagSerializer
