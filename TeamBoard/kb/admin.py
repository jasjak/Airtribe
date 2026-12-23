from django.contrib import admin

from .models import Company, IdempotencyRecord, KBEntry, QueryLog


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('id', 'company_name', 'user', 'role', 'created_at')
    list_filter = ('role',)
    search_fields = ('company_name', 'user__username')


@admin.register(KBEntry)
class KBEntryAdmin(admin.ModelAdmin):
    list_display = ('id', 'category', '__str__', 'created_at')
    list_filter = ('category',)
    search_fields = ('question', 'answer')


@admin.register(QueryLog)
class QueryLogAdmin(admin.ModelAdmin):
    list_display = ('id', 'company', 'search_term', 'results_count', 'queried_at')
    list_filter = ('company',)
    search_fields = ('search_term', 'company__company_name')


@admin.register(IdempotencyRecord)
class IdempotencyRecordAdmin(admin.ModelAdmin):
    list_display = ('id', 'scope', 'endpoint', 'idempotency_key', 'status_code', 'created_at')
    list_filter = ('endpoint', 'status_code')
