import hashlib
import json

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .models import IdempotencyRecord, KBEntry, QueryLog
from .permissions import IsAdminUser
from .serializers import (
    KBEntryResultSerializer,
    KBQuerySerializer,
    LoginSerializer,
    RegisterSerializer,
)
from .signals import _generate_unique_api_key


def _canonical_request_hash(data) -> str:
    """Compute a deterministic SHA-256 hash of a parsed JSON request payload."""
    canonical = json.dumps(data, sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def _parse_pagination_params(request):
    """Parse optional limit and offset query parameters for KB search."""
    raw_limit = request.query_params.get('limit')
    raw_offset = request.query_params.get('offset')
    if raw_limit is None and raw_offset is None:
        return None, None

    limit = None
    offset = 0
    if raw_limit is not None:
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            raise ValidationError({'limit': ['limit must be an integer between 1 and 100.']})
        if limit < 1 or limit > 100:
            raise ValidationError({'limit': ['limit must be between 1 and 100.']})

    if raw_offset is not None:
        try:
            offset = int(raw_offset)
        except (TypeError, ValueError):
            raise ValidationError({'offset': ['offset must be a non-negative integer.']})
        if offset < 0:
            raise ValidationError({'offset': ['offset must be a non-negative integer.']})

    return limit, offset


def _execute_with_idempotency(request, scope: str, endpoint: str, handler):
    """Execute a handler with optional PostgreSQL-backed Idempotency-Key support."""
    raw_key = request.headers.get('Idempotency-Key')
    if raw_key is None:
        status_code, payload = handler()
        return Response(payload, status=status_code)

    key = raw_key.strip()
    if not key or len(key) > 128:
        return Response(
            {'detail': 'Idempotency-Key must be a non-empty string up to 128 characters.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    request_hash = _canonical_request_hash(request.data)

    existing = IdempotencyRecord.objects.filter(
        scope=scope,
        endpoint=endpoint,
        idempotency_key=key,
    ).first()
    if existing is not None:
        if existing.request_hash != request_hash:
            return Response(
                {'detail': 'Idempotency-Key reused with a different request payload.'},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(existing.response_body, status=existing.status_code)

    try:
        with transaction.atomic():
            status_code, payload = handler()
            if status_code < 500:
                IdempotencyRecord.objects.create(
                    scope=scope,
                    endpoint=endpoint,
                    idempotency_key=key,
                    request_hash=request_hash,
                    status_code=status_code,
                    response_body=payload,
                )
        return Response(payload, status=status_code)
    except IntegrityError:
        winner = IdempotencyRecord.objects.filter(
            scope=scope,
            endpoint=endpoint,
            idempotency_key=key,
        ).first()
        if winner is None:
            raise
        if winner.request_hash != request_hash:
            return Response(
                {'detail': 'Idempotency-Key reused with a different request payload.'},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(winner.response_body, status=winner.status_code)


class RegisterView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        def _handle():
            serializer = RegisterSerializer(data=request.data)
            if not serializer.is_valid():
                return status.HTTP_400_BAD_REQUEST, serializer.errors

            data = serializer.validated_data
            try:
                with transaction.atomic():
                    user = User.objects.create_user(
                        username=data['username'],
                        password=data['password'],
                        email=data['email'],
                    )
                    company = user.company
                    company.company_name = data['company_name']
                    company.save(update_fields=['company_name'])
            except IntegrityError:
                return status.HTTP_400_BAD_REQUEST, {
                    'username': ['A user with that username already exists.']
                }

            access = str(RefreshToken.for_user(user).access_token)
            return status.HTTP_201_CREATED, {
                'username': user.username,
                'company_name': company.company_name,
                'api_key': company.api_key,
                'access': access,
            }

        return _execute_with_idempotency(
            request=request,
            scope='public:register',
            endpoint='/api/auth/register/',
            handler=_handle,
        )


class LoginView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        user = authenticate(
            request=request,
            username=data['username'],
            password=data['password'],
        )
        if user is None:
            return Response(
                {'detail': 'Invalid credentials.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            company = user.company
        except ObjectDoesNotExist:
            return Response(
                {'detail': 'User account has no associated company profile.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        access = str(RefreshToken.for_user(user).access_token)
        return Response(
            {
                'access': access,
                'company_name': company.company_name,
                'api_key': company.api_key,
            },
            status=status.HTTP_200_OK,
        )


class RotateAPIKeyView(APIView):
    def post(self, request):
        try:
            company = request.user.company
        except ObjectDoesNotExist:
            return Response(
                {'detail': 'Authenticated user has no associated company profile.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        with transaction.atomic():
            company.api_key = _generate_unique_api_key()
            company.save(update_fields=['api_key'])

        return Response(
            {
                'company_name': company.company_name,
                'api_key': company.api_key,
            },
            status=status.HTTP_200_OK,
        )


class KBQueryView(APIView):
    def post(self, request):
        try:
            company = request.user.company
        except ObjectDoesNotExist:
            return Response(
                {'detail': 'Authenticated user has no associated company profile.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        limit, offset = _parse_pagination_params(request)

        def _handle():
            serializer = KBQuerySerializer(data=request.data)
            if not serializer.is_valid():
                return status.HTTP_400_BAD_REQUEST, serializer.errors

            search_term = serializer.validated_data['search']
            with transaction.atomic():
                entries = list(
                    KBEntry.objects.filter(
                        Q(question__icontains=search_term)
                        | Q(answer__icontains=search_term)
                    ).order_by('id')
                )
                count = len(entries)
                QueryLog.objects.create(
                    company=company,
                    search_term=search_term,
                    results_count=count,
                )

            if limit is not None:
                sliced_entries = entries[offset : offset + limit]
            elif offset:
                sliced_entries = entries[offset:]
            else:
                sliced_entries = entries

            results = KBEntryResultSerializer(sliced_entries, many=True).data
            return status.HTTP_200_OK, {
                'search': search_term,
                'count': count,
                'results': results,
            }

        return _execute_with_idempotency(
            request=request,
            scope=f'company:{company.id}',
            endpoint='/api/kb/query/',
            handler=_handle,
        )


class UsageSummaryView(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        total_queries = QueryLog.objects.aggregate(total=Count('id'))['total'] or 0
        active_companies = QueryLog.objects.values('company').distinct().count()
        top_search_terms = list(
            QueryLog.objects.values('search_term')
            .annotate(count=Count('id'))
            .order_by('-count', 'search_term')[:5]
        )
        return Response(
            {
                'total_queries': total_queries,
                'active_companies': active_companies,
                'top_search_terms': top_search_terms,
            },
            status=status.HTTP_200_OK,
        )
