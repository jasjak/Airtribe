import uuid

from django.db import models, transaction

from users.models import User


class Workspace(models.Model):
    """Collaborative workspace container for documents and team members."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    owner = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="owned_workspaces",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        """Persist workspace and atomically add its owner as an ADMIN member on creation."""
        is_adding = self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if is_adding:
                WorkspaceMember.objects.create(
                    workspace=self,
                    user=self.owner,
                    role=WorkspaceMember.Role.ADMIN,
                )


class WorkspaceMember(models.Model):
    """Membership linking a User to a Workspace with a specific role."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        EDITOR = "editor", "Editor"
        VIEWER = "viewer", "Viewer"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="workspace_memberships",
    )
    role = models.CharField(max_length=20, choices=Role.choices)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user"],
                name="unique_workspace_member",
            )
        ]
        ordering = ["joined_at"]

    def __str__(self) -> str:
        return f"{self.user_id} in {self.workspace_id} ({self.role})"
