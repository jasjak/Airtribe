from django.core.exceptions import ObjectDoesNotExist
from rest_framework.permissions import BasePermission

from .models import Company


class IsAdminUser(BasePermission):
    """Allow access strictly to authenticated users whose Company.role is ADMIN."""

    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return False
        try:
            company = user.company
        except ObjectDoesNotExist:
            return False
        if company is None:
            return False
        return company.role == Company.Role.ADMIN
