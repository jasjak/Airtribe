import uuid

from django.db import models, transaction

from users.models import User
from workspaces.models import Workspace


class Document(models.Model):
    """Collaborative document whose every save creates an immutable DocumentVersion."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=255)
    content = models.TextField()
    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="documents",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_documents",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["updated_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.status})"

    def save(self, *args, saved_by: User | None = None, **kwargs) -> None:
        """Persist document and atomically snapshot a sequential DocumentVersion."""
        with transaction.atomic():
            if not self._state.adding:
                Document.objects.select_for_update().filter(pk=self.pk).exists()
            super().save(*args, **kwargs)
            locked_doc = Document.objects.select_for_update().get(pk=self.pk)
            next_version = DocumentVersion.objects.filter(document=locked_doc).count() + 1
            acting_user = saved_by or getattr(self, "_audit_actor", None) or self.created_by
            DocumentVersion.objects.create(
                document=locked_doc,
                content=self.content,
                version_number=next_version,
                saved_by=acting_user,
            )


class DocumentVersion(models.Model):
    """Immutable version snapshot captured on every Document save."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name="versions",
    )
    content = models.TextField()
    version_number = models.PositiveIntegerField()
    saved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="document_versions",
    )
    saved_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["version_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["document", "version_number"],
                name="unique_document_version_number",
            )
        ]

    def __str__(self) -> str:
        return f"{self.document_id} v{self.version_number}"
