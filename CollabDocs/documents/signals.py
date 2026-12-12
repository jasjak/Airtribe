from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from audit.models import AuditLog

from .models import Document


@receiver(pre_save, sender=Document, dispatch_uid="documents_document_pre_save_state")
def capture_document_adding_state(sender, instance: Document, **kwargs) -> None:
    """Capture instance._state.adding before Django clears it during save_base."""
    instance._was_adding = instance._state.adding


@receiver(post_save, sender=Document, dispatch_uid="documents_document_post_save_audit")
def log_document_audit(sender, instance: Document, created: bool, **kwargs) -> None:
    """Write a single AuditLog record inside the Document save atomic block."""
    is_created = getattr(instance, "_was_adding", created)
    action = "created" if is_created else "updated"
    actor = getattr(instance, "_audit_actor", None) or instance.created_by
    AuditLog.objects.create(
        actor=actor,
        action=action,
        model_name="Document",
        object_id=str(instance.pk),
    )
