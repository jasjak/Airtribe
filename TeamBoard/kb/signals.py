import secrets

from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Company


def _generate_unique_api_key() -> str:
    """Generate a URL-safe API key guaranteed not to collide with existing keys."""
    for _ in range(10):
        candidate = secrets.token_urlsafe(32)
        if not Company.objects.filter(api_key=candidate).exists():
            return candidate
    raise RuntimeError('Failed to generate a unique API key after multiple attempts.')


@receiver(post_save, sender=User)
def create_company_for_user(sender, instance, created, **kwargs):
    """Auto-create a Company profile with a server-generated API key on first User save."""
    if not created and not instance._state.adding:
        return
    Company.objects.create(
        user=instance,
        company_name=instance.username,
        api_key=_generate_unique_api_key(),
        role=Company.Role.CLIENT,
    )
