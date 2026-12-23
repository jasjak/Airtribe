from django.core.management.base import BaseCommand

from kb.models import KBEntry

SEED_ENTRIES = [
    {
        'category': KBEntry.Category.DATABASE,
        'question': 'What is select_related in Django ORM and when should I use it?',
        'answer': (
            'select_related performs a SQL JOIN on single-valued relationships '
            '(ForeignKey and OneToOneField) to fetch related objects in a single query, '
            'eliminating N+1 query overhead when accessing related models.'
        ),
    },
    {
        'category': KBEntry.Category.DATABASE,
        'question': 'How does transaction.atomic() protect data integrity in PostgreSQL?',
        'answer': (
            'transaction.atomic() wraps a block of database operations in a single SQL '
            'transaction so that if any exception occurs—such as failing to write a '
            'QueryLog—all preceding writes are rolled back together.'
        ),
    },
    {
        'category': KBEntry.Category.DATABASE,
        'question': 'When should I use prefetch_related instead of select_related?',
        'answer': (
            'Use prefetch_related for ManyToManyField and reverse ForeignKey relations '
            'where a SQL JOIN would duplicate parent rows; Django runs a separate '
            'lookup query and joins the results in Python.'
        ),
    },
    {
        'category': KBEntry.Category.FRAMEWORK,
        'question': 'How do Django Q objects enable complex OR queries?',
        'answer': (
            'Q objects encapsulate SQL WHERE conditions that can be combined with | (OR), '
            '& (AND), and ~ (NOT). For example, Q(question__icontains=term) | '
            'Q(answer__icontains=term) searches across multiple text columns safely.'
        ),
    },
    {
        'category': KBEntry.Category.FRAMEWORK,
        'question': 'How do Django post_save signals work with AppConfig.ready()?',
        'answer': (
            'Register @receiver(post_save, sender=User) in signals.py and import it '
            'inside AppConfig.ready() in apps.py. Check created or instance._state.adding '
            'so profile creation only runs on the initial insert.'
        ),
    },
    {
        'category': KBEntry.Category.FRAMEWORK,
        'question': 'How do you enforce custom role-based permissions in DRF?',
        'answer': (
            'Subclass rest_framework.permissions.BasePermission, implement '
            'has_permission(self, request, view), and check a domain role field such as '
            'request.user.company.role == Company.Role.ADMIN instead of is_staff.'
        ),
    },
    {
        'category': KBEntry.Category.API,
        'question': 'How does JWT token authentication work in Django REST Framework?',
        'answer': (
            'Configure rest_framework_simplejwt.authentication.JWTAuthentication in '
            'DEFAULT_AUTHENTICATION_CLASSES. Clients send Authorization: Bearer <JWT token> '
            'headers, and public endpoints override authentication_classes = [].'
        ),
    },
    {
        'category': KBEntry.Category.API,
        'question': 'How do you implement concurrency-safe Idempotency-Key handling?',
        'answer': (
            'Store idempotency records in PostgreSQL with a UniqueConstraint on '
            '(scope, endpoint, idempotency_key) and a SHA-256 request payload hash. '
            'Inside transaction.atomic(), return the stored response on retry or 409 on mismatch.'
        ),
    },
    {
        'category': KBEntry.Category.API,
        'question': 'Why should API keys be generated server-side with secrets.token_urlsafe?',
        'answer': (
            'Using Python secrets.token_urlsafe(32) inside a post_save signal guarantees '
            'cryptographically strong, unique API keys without trusting client input '
            'or risking predictable identifiers.'
        ),
    },
    {
        'category': KBEntry.Category.CLOUD,
        'question': 'How should PostgreSQL credentials be managed in containerized deployments?',
        'answer': (
            'Never hardcode database passwords or SECRET_KEY in settings.py. Load them '
            'from environment variables or .env via python-dotenv and fail loudly at '
            'startup if required variables are missing.'
        ),
    },
    {
        'category': KBEntry.Category.CLOUD,
        'question': 'How do Docker Compose healthchecks prevent race conditions with PostgreSQL?',
        'answer': (
            'Configure a pg_isready healthcheck on the PostgreSQL service in '
            'docker-compose.yml so dependent application containers and tools wait '
            'until the database is ready to accept connections.'
        ),
    },
    {
        'category': KBEntry.Category.CLOUD,
        'question': 'How do B-tree and GIN trigram indexes affect icontains search at scale?',
        'answer': (
            'Standard B-tree indexes accelerate exact lookups and prefix matches, whereas '
            'leading-wildcard icontains queries perform sequential scans unless backed by '
            'PostgreSQL pg_trgm GIN indexes or full-text search vectors.'
        ),
    },
    {
        'category': KBEntry.Category.GENERAL,
        'question': 'Why should usage-based billing APIs log zero-result queries?',
        'answer': (
            'Every search consumes compute and represents customer API usage. Writing a '
            'QueryLog row inside transaction.atomic() even when results_count == 0 '
            'ensures accurate billing and reveals knowledge base content gaps.'
        ),
    },
    {
        'category': KBEntry.Category.GENERAL,
        'question': 'What is the core security invariant for multi-tenant B2B APIs?',
        'answer': (
            'Never trust company_id, user_id, owner, or role from the request body. '
            'Always derive the acting tenant from the validated server-side credential '
            'such as request.user.company via JWT token authentication.'
        ),
    },
]


class Command(BaseCommand):
    help = 'Idempotently seed the TeamBoard Knowledge Base with technical Q&A entries.'

    def handle(self, *args, **options):
        created_count = 0
        for entry in SEED_ENTRIES:
            _, created = KBEntry.objects.get_or_create(
                question=entry['question'],
                defaults={
                    'answer': entry['answer'],
                    'category': entry['category'],
                },
            )
            if created:
                created_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Seeded {created_count} new KBEntry records '
                f'(total in database: {KBEntry.objects.count()}).'
            )
        )
