import hashlib
import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.db import IntegrityError
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from kb.models import Company, IdempotencyRecord, KBEntry, QueryLog


class AuthAndSignalTests(APITestCase):
    def setUp(self):
        self.register_url = reverse('auth-register')
        self.login_url = reverse('auth-login')

    def test_register_creates_company_and_api_key_and_ignores_role_escalation(self):
        payload = {
            'username': 'acmecorp',
            'password': 'securepass123',
            'company_name': 'Acme Corp',
            'email': 'dev@acmecorp.com',
            'role': 'admin',
            'api_key': 'spoofed-key',
            'is_staff': True,
            'is_superuser': True,
        }
        response = self.client.post(self.register_url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['username'], 'acmecorp')
        self.assertEqual(response.data['company_name'], 'Acme Corp')
        self.assertTrue(response.data['api_key'])
        self.assertNotEqual(response.data['api_key'], 'spoofed-key')
        self.assertTrue(response.data['access'])

        user = User.objects.get(username='acmecorp')
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(user.company.role, Company.Role.CLIENT)
        self.assertEqual(user.company.api_key, response.data['api_key'])

    def test_register_duplicate_and_case_insensitive_username_returns_400(self):
        payload = {
            'username': 'AcmeCorp',
            'password': 'securepass123',
            'company_name': 'Acme Corp',
            'email': 'dev@acmecorp.com',
        }
        first = self.client.post(self.register_url, payload, format='json')
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)

        exact_dup = self.client.post(self.register_url, payload, format='json')
        self.assertEqual(exact_dup.status_code, status.HTTP_400_BAD_REQUEST)

        ci_dup_payload = dict(payload, username='acmecorp')
        ci_dup = self.client.post(self.register_url, ci_dup_payload, format='json')
        self.assertEqual(ci_dup.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_validation_errors_and_malformed_json(self):
        invalid_payloads = [
            {},
            {'username': '   ', 'password': 'securepass123', 'company_name': 'X', 'email': 'a@b.com'},
            {'username': 'u1', 'password': '123', 'company_name': 'X', 'email': 'a@b.com'},
            {'username': 'u2', 'password': 'securepass123', 'company_name': '  ', 'email': 'a@b.com'},
            {'username': 'u3', 'password': 'securepass123', 'company_name': 'X', 'email': 'not-an-email'},
        ]
        for payload in invalid_payloads:
            res = self.client.post(self.register_url, payload, format='json')
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        malformed = self.client.post(
            self.register_url,
            data='{"username": "badjson",',
            content_type='application/json',
        )
        self.assertEqual(malformed.status_code, status.HTTP_400_BAD_REQUEST)

    def test_login_success_and_invalid_credentials(self):
        self.client.post(
            self.register_url,
            {
                'username': 'loginco',
                'password': 'securepass123',
                'company_name': 'Login Co',
                'email': 'login@co.com',
            },
            format='json',
        )

        ok = self.client.post(
            self.login_url,
            {'username': 'loginco', 'password': 'securepass123'},
            format='json',
        )
        self.assertEqual(ok.status_code, status.HTTP_200_OK)
        self.assertIn('access', ok.data)
        self.assertEqual(ok.data['company_name'], 'Login Co')
        self.assertTrue(ok.data['api_key'])

        wrong_pw = self.client.post(
            self.login_url,
            {'username': 'loginco', 'password': 'wrongpassword'},
            format='json',
        )
        self.assertEqual(wrong_pw.status_code, status.HTTP_401_UNAUTHORIZED)

        missing = self.client.post(self.login_url, {'username': 'loginco'}, format='json')
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)

    def test_login_user_without_company_returns_403(self):
        user = User.objects.create_user(username='orphan', password='securepass123')
        user.company.delete()
        res = self.client.post(
            self.login_url,
            {'username': 'orphan', 'password': 'securepass123'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)


class KBQueryAndRBACTests(APITestCase):
    def setUp(self):
        self.register_url = reverse('auth-register')
        self.query_url = reverse('kb-query')
        self.usage_url = reverse('admin-usage-summary')

        call_command('seed_kb')

        reg_a = self.client.post(
            self.register_url,
            {
                'username': 'company_a',
                'password': 'securepass123',
                'company_name': 'Company A',
                'email': 'a@company.com',
            },
            format='json',
        )
        self.token_a = reg_a.data['access']
        self.company_a = Company.objects.get(user__username='company_a')

        reg_b = self.client.post(
            self.register_url,
            {
                'username': 'company_b',
                'password': 'securepass123',
                'company_name': 'Company B',
                'email': 'b@company.com',
            },
            format='json',
        )
        self.token_b = reg_b.data['access']
        self.company_b = Company.objects.get(user__username='company_b')

        reg_admin = self.client.post(
            self.register_url,
            {
                'username': 'admin_co',
                'password': 'securepass123',
                'company_name': 'Admin Co',
                'email': 'admin@company.com',
            },
            format='json',
        )
        self.admin_token = reg_admin.data['access']
        admin_company = Company.objects.get(user__username='admin_co')
        admin_company.role = Company.Role.ADMIN
        admin_company.save(update_fields=['role'])

    def test_query_requires_valid_jwt(self):
        no_auth = self.client.post(self.query_url, {'search': 'select_related'}, format='json')
        self.assertEqual(no_auth.status_code, status.HTTP_401_UNAUTHORIZED)

        self.client.credentials(HTTP_AUTHORIZATION='Bearer invalid.token.value')
        bad_auth = self.client.post(self.query_url, {'search': 'select_related'}, format='json')
        self.assertEqual(bad_auth.status_code, status.HTTP_401_UNAUTHORIZED)

        expired = AccessToken.for_user(self.company_a.user)
        expired.set_exp(lifetime=timedelta(seconds=-10))
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {str(expired)}')
        exp_auth = self.client.post(self.query_url, {'search': 'select_related'}, format='json')
        self.assertEqual(exp_auth.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_query_hits_and_zero_hits_log_usage_and_ignore_spoofed_company_id(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.token_a}')
        hit = self.client.post(
            self.query_url,
            {'search': '  select_related  ', 'company_id': self.company_b.id},
            format='json',
        )
        self.assertEqual(hit.status_code, status.HTTP_200_OK)
        self.assertEqual(hit.data['search'], 'select_related')
        self.assertGreaterEqual(hit.data['count'], 1)
        self.assertIsInstance(hit.data['results'][0]['id'], str)

        miss = self.client.post(
            self.query_url,
            {'search': 'nonexistent_xyz_keyword_999'},
            format='json',
        )
        self.assertEqual(miss.status_code, status.HTTP_200_OK)
        self.assertEqual(miss.data['count'], 0)
        self.assertEqual(miss.data['results'], [])

        logs = QueryLog.objects.filter(company=self.company_a).order_by('id')
        self.assertEqual(logs.count(), 2)
        self.assertEqual(logs[0].search_term, 'select_related')
        self.assertEqual(logs[1].search_term, 'nonexistent_xyz_keyword_999')
        self.assertEqual(logs[1].results_count, 0)
        self.assertEqual(QueryLog.objects.filter(company=self.company_b).count(), 0)

    def test_query_validation_special_chars_and_method_not_allowed(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.token_a}')

        for bad_payload in [
            {},
            {'search': ''},
            {'search': '   '},
            {'search': 12345},
            {'search': 'x' * 256},
        ]:
            res = self.client.post(self.query_url, bad_payload, format='json')
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        wildcard = self.client.post(self.query_url, {'search': '%_\\'}, format='json')
        self.assertEqual(wildcard.status_code, status.HTTP_200_OK)
        self.assertEqual(wildcard.data['count'], 0)

        wrong_method = self.client.get(self.query_url)
        self.assertEqual(wrong_method.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_usage_summary_rbac_and_aggregation(self):
        # Empty QueryLog returns zeros for ADMIN
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        empty_res = self.client.get(self.usage_url)
        self.assertEqual(empty_res.status_code, status.HTTP_200_OK)
        self.assertEqual(
            empty_res.data,
            {'total_queries': 0, 'active_companies': 0, 'top_search_terms': []},
        )

        # CLIENT gets 403 even if is_staff=True and is_superuser=True
        self.company_a.user.is_staff = True
        self.company_a.user.is_superuser = True
        self.company_a.user.save(update_fields=['is_staff', 'is_superuser'])
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.token_a}')
        client_res = self.client.get(self.usage_url)
        self.assertEqual(client_res.status_code, status.HTTP_403_FORBIDDEN)

        # Generate queries across two companies
        for term in ['select_related', 'select_related', 'JWT token']:
            self.client.post(self.query_url, {'search': term}, format='json')

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.token_b}')
        for term in ['select_related', 'Q objects', 'signals', 'atomic', 'cloud']:
            self.client.post(self.query_url, {'search': term}, format='json')

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.admin_token}')
        summary = self.client.get(self.usage_url)
        self.assertEqual(summary.status_code, status.HTTP_200_OK)
        self.assertEqual(summary.data['total_queries'], 8)
        self.assertEqual(summary.data['active_companies'], 2)
        self.assertEqual(len(summary.data['top_search_terms']), 5)
        self.assertEqual(
            summary.data['top_search_terms'][0],
            {'search_term': 'select_related', 'count': 3},
        )

    def test_seed_kb_is_idempotent_and_str_truncates(self):
        initial_count = KBEntry.objects.count()
        self.assertGreaterEqual(initial_count, 12)
        call_command('seed_kb')
        self.assertEqual(KBEntry.objects.count(), initial_count)
        entry = KBEntry.objects.first()
        self.assertLessEqual(len(str(entry)), 80)


class IdempotencyAndAtomicityTests(TransactionTestCase):
    def setUp(self):
        self.client = APIClient()
        self.register_url = reverse('auth-register')
        self.query_url = reverse('kb-query')

    def test_register_idempotency_replay_and_conflict(self):
        payload = {
            'username': 'idem_co',
            'password': 'securepass123',
            'company_name': 'Idem Co',
            'email': 'idem@co.com',
        }
        res1 = self.client.post(
            self.register_url,
            payload,
            format='json',
            HTTP_IDEMPOTENCY_KEY='reg-key-1',
        )
        self.assertEqual(res1.status_code, status.HTTP_201_CREATED)

        res2 = self.client.post(
            self.register_url,
            payload,
            format='json',
            HTTP_IDEMPOTENCY_KEY='reg-key-1',
        )
        self.assertEqual(res2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res1.data, res2.data)
        self.assertEqual(User.objects.filter(username='idem_co').count(), 1)

        mismatch = self.client.post(
            self.register_url,
            dict(payload, company_name='Different Co'),
            format='json',
            HTTP_IDEMPOTENCY_KEY='reg-key-1',
        )
        self.assertEqual(mismatch.status_code, status.HTTP_409_CONFLICT)

        bad_key = self.client.post(
            self.register_url,
            payload,
            format='json',
            HTTP_IDEMPOTENCY_KEY='   ',
        )
        self.assertEqual(bad_key.status_code, status.HTTP_400_BAD_REQUEST)

    def test_query_idempotency_and_concurrent_integrity_race(self):
        reg = self.client.post(
            self.register_url,
            {
                'username': 'q_idem',
                'password': 'securepass123',
                'company_name': 'Q Idem',
                'email': 'q@idem.com',
            },
            format='json',
        )
        token = reg.data['access']
        company = Company.objects.get(user__username='q_idem')
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

        res1 = self.client.post(
            self.query_url,
            {'search': 'select_related'},
            format='json',
            HTTP_IDEMPOTENCY_KEY='q-key-1',
        )
        self.assertEqual(res1.status_code, status.HTTP_200_OK)

        res2 = self.client.post(
            self.query_url,
            {'search': 'select_related'},
            format='json',
            HTTP_IDEMPOTENCY_KEY='q-key-1',
        )
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        self.assertEqual(QueryLog.objects.filter(company=company).count(), 1)

        # Simulate a concurrent IntegrityError when inserting IdempotencyRecord
        winner_payload = {'search': 'select_related', 'count': 0, 'results': []}
        canonical = json.dumps({'search': 'select_related'}, sort_keys=True, separators=(',', ':'))
        import hashlib
        req_hash = hashlib.sha256(canonical.encode('utf-8')).hexdigest()

        IdempotencyRecord.objects.create(
            scope=f'company:{company.id}',
            endpoint='/api/kb/query/',
            idempotency_key='race-key',
            request_hash=req_hash,
            status_code=200,
            response_body=winner_payload,
        )

        # Force .first() on initial lookup to miss, then .create() to raise IntegrityError
        original_filter = IdempotencyRecord.objects.filter
        call_state = {'count': 0}

        def simulated_race_filter(*args, **kwargs):
            qs = original_filter(*args, **kwargs)
            call_state['count'] += 1
            if call_state['count'] == 1:
                return IdempotencyRecord.objects.none()
            return qs

        with patch.object(IdempotencyRecord.objects, 'filter', side_effect=simulated_race_filter):
            with patch.object(IdempotencyRecord.objects, 'create', side_effect=IntegrityError('duplicate')):
                race_res = self.client.post(
                    self.query_url,
                    {'search': 'select_related'},
                    format='json',
                    HTTP_IDEMPOTENCY_KEY='race-key',
                )
        self.assertEqual(race_res.status_code, status.HTTP_200_OK)
        self.assertEqual(race_res.data, winner_payload)
        # Losing concurrent transaction's QueryLog must have been rolled back
        self.assertEqual(QueryLog.objects.filter(company=company).count(), 1)

    def test_atomic_rollback_when_querylog_fails(self):
        reg = self.client.post(
            self.register_url,
            {
                'username': 'atomic_co',
                'password': 'securepass123',
                'company_name': 'Atomic Co',
                'email': 'atomic@co.com',
            },
            format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {reg.data['access']}")

        with patch.object(QueryLog.objects, 'create', side_effect=RuntimeError('Simulated DB write error')):
            with self.assertRaises(RuntimeError):
                self.client.post(self.query_url, {'search': 'select_related'}, format='json')

        self.assertEqual(QueryLog.objects.count(), 0)


class HardeningExtensionsTests(APITestCase):
    def setUp(self):
        cache.clear()
        call_command('seed_kb')
        self.register_url = reverse('auth-register')
        self.rotate_url = reverse('auth-rotate-api-key')
        self.query_url = reverse('kb-query')

        reg = self.client.post(
            self.register_url,
            {
                'username': 'ext_co',
                'password': 'securepass123',
                'company_name': 'Ext Co',
                'email': 'ext@co.com',
            },
            format='json',
        )
        self.token = reg.data['access']
        self.api_key = reg.data['api_key']
        self.company = Company.objects.get(user__username='ext_co')

    def test_api_key_authentication_and_rotation(self):
        res_ok = self.client.post(
            self.query_url,
            {'search': 'Django'},
            format='json',
            HTTP_X_API_KEY=self.api_key,
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        self.assertGreater(res_ok.data['count'], 0)

        for bad_key in ['', '   ', 'nonexistent-key']:
            res_bad = self.client.post(
                self.query_url,
                {'search': 'Django'},
                format='json',
                HTTP_X_API_KEY=bad_key,
            )
            self.assertEqual(res_bad.status_code, status.HTTP_401_UNAUTHORIZED)

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.token}')
        rot = self.client.post(self.rotate_url)
        self.assertEqual(rot.status_code, status.HTTP_200_OK)
        new_key = rot.data['api_key']
        self.assertNotEqual(new_key, self.api_key)

        self.client.credentials()
        old_res = self.client.post(
            self.query_url,
            {'search': 'Django'},
            format='json',
            HTTP_X_API_KEY=self.api_key,
        )
        self.assertEqual(old_res.status_code, status.HTTP_401_UNAUTHORIZED)

        new_res = self.client.post(
            self.query_url,
            {'search': 'Django'},
            format='json',
            HTTP_X_API_KEY=new_key,
        )
        self.assertEqual(new_res.status_code, status.HTTP_200_OK)

    def test_query_optional_pagination_and_validation(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.token}')
        full = self.client.post(self.query_url, {'search': 'Django'}, format='json')
        total = full.data['count']
        self.assertGreaterEqual(total, 2)

        paged = self.client.post(
            f'{self.query_url}?limit=1&offset=1',
            {'search': 'Django'},
            format='json',
        )
        self.assertEqual(paged.status_code, status.HTTP_200_OK)
        self.assertEqual(paged.data['count'], total)
        self.assertEqual(len(paged.data['results']), 1)
        self.assertEqual(paged.data['results'][0]['id'], full.data['results'][1]['id'])

        for qs in ['?limit=0', '?limit=101', '?limit=abc', '?offset=-1', '?offset=xyz']:
            bad = self.client.post(f'{self.query_url}{qs}', {'search': 'Django'}, format='json')
            self.assertEqual(bad.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rate_limiting_returns_429_when_exceeded(self):
        from rest_framework.throttling import UserRateThrottle

        cache.clear()
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.token}')
        with patch.dict(UserRateThrottle.THROTTLE_RATES, {'user': '2/min'}):
            r1 = self.client.post(self.query_url, {'search': 'Django'}, format='json')
            r2 = self.client.post(self.query_url, {'search': 'Django'}, format='json')
            r3 = self.client.post(self.query_url, {'search': 'Django'}, format='json')
        self.assertEqual(r1.status_code, status.HTTP_200_OK)
        self.assertEqual(r2.status_code, status.HTTP_200_OK)
        self.assertEqual(r3.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_cleanup_idempotency_command(self):
        old_rec = IdempotencyRecord.objects.create(
            scope='company:1',
            endpoint='/api/kb/query/',
            idempotency_key='old-key',
            request_hash='0' * 64,
            status_code=200,
            response_body={},
        )
        IdempotencyRecord.objects.filter(id=old_rec.id).update(
            created_at=timezone.now() - timedelta(hours=30)
        )
        fresh_rec = IdempotencyRecord.objects.create(
            scope='company:1',
            endpoint='/api/kb/query/',
            idempotency_key='fresh-key',
            request_hash='1' * 64,
            status_code=200,
            response_body={},
        )

        call_command('cleanup_idempotency', hours=24)
        self.assertFalse(IdempotencyRecord.objects.filter(id=old_rec.id).exists())
        self.assertTrue(IdempotencyRecord.objects.filter(id=fresh_rec.id).exists())

        with self.assertRaises(CommandError):
            call_command('cleanup_idempotency', hours=0)
