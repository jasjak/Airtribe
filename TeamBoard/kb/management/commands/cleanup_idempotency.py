from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from kb.models import IdempotencyRecord


class Command(BaseCommand):
    help = 'Delete IdempotencyRecord rows older than the configured TTL.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--hours',
            type=int,
            default=24,
            help='Retention window in hours (default: 24).',
        )

    def handle(self, *args, **options):
        hours = options['hours']
        if hours < 1:
            raise CommandError('--hours must be at least 1.')

        cutoff = timezone.now() - timedelta(hours=hours)
        deleted_count, _ = IdempotencyRecord.objects.filter(created_at__lt=cutoff).delete()
        self.stdout.write(
            self.style.SUCCESS(
                f'Deleted {deleted_count} expired IdempotencyRecord rows older than {hours}h.'
            )
        )
