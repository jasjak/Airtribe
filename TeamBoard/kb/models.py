from django.contrib.auth.models import User
from django.contrib.postgres.indexes import GinIndex
from django.db import models


class Company(models.Model):
    class Role(models.TextChoices):
        ADMIN = 'admin', 'Admin'
        CLIENT = 'client', 'Client'

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='company',
    )
    company_name = models.CharField(max_length=255)
    api_key = models.CharField(max_length=64, unique=True, blank=True)
    role = models.CharField(
        max_length=10,
        choices=Role.choices,
        default=Role.CLIENT,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.company_name} ({self.role})'


class KBEntry(models.Model):
    class Category(models.TextChoices):
        API = 'api', 'API'
        DATABASE = 'database', 'Database'
        CLOUD = 'cloud', 'Cloud'
        FRAMEWORK = 'framework', 'Framework'
        GENERAL = 'general', 'General'

    question = models.TextField()
    answer = models.TextField()
    category = models.CharField(max_length=20, choices=Category.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['category'], name='kbentry_category_idx'),
            GinIndex(
                fields=['question'],
                name='kbentry_question_trgm_idx',
                opclasses=['gin_trgm_ops'],
            ),
            GinIndex(
                fields=['answer'],
                name='kbentry_answer_trgm_idx',
                opclasses=['gin_trgm_ops'],
            ),
        ]

    def __str__(self):
        return self.question[:80]


class QueryLog(models.Model):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='query_logs',
    )
    search_term = models.CharField(max_length=255)
    results_count = models.IntegerField()
    queried_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['search_term'], name='qlog_search_term_idx'),
            models.Index(fields=['queried_at'], name='qlog_queried_at_idx'),
            models.Index(fields=['company', 'queried_at'], name='qlog_company_queried_idx'),
        ]

    def __str__(self):
        return f'{self.company.company_name}: {self.search_term} ({self.results_count})'


class IdempotencyRecord(models.Model):
    scope = models.CharField(max_length=128)
    endpoint = models.CharField(max_length=128)
    idempotency_key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    status_code = models.PositiveSmallIntegerField()
    response_body = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['scope', 'endpoint', 'idempotency_key'],
                name='uniq_idempotency_scope_ep_key',
            ),
        ]

    def __str__(self):
        return f'{self.scope} {self.endpoint} [{self.idempotency_key}]'
