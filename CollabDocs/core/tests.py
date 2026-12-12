import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from unittest.mock import patch

from django.db import connections
from django.test import TransactionTestCase
from rest_framework import status
from rest_framework.test import APIClient

from core.models import IdempotencyRecord
from users.models import User


class IdempotencyAndMiddlewareTests(TransactionTestCase):
    def test_request_logging_middleware_prints_expected_format(self) -> None:
        client = APIClient()
        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = client.get("/api/users/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        output = buf.getvalue().strip()
        self.assertIn("[GET] [/api/users/] [200]", output)
        self.assertTrue(output.endswith("ms"))

    def test_idempotency_key_validation_and_replay_and_conflicts(self) -> None:
        client = APIClient()
        payload = {
            "first_name": "Idem",
            "last_name": "Potent",
            "email": "idem@example.com",
            "phone": "+15556000001",
        }

        # Empty and >255 keys rejected with 400
        self.assertEqual(
            client.post("/api/users/", payload, format="json", HTTP_IDEMPOTENCY_KEY="   ").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.post("/api/users/", payload, format="json", HTTP_IDEMPOTENCY_KEY="x" * 256).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # First request succeeds
        first = client.post("/api/users/", payload, format="json", HTTP_IDEMPOTENCY_KEY="key-user-1")
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertNotIn("X-Idempotent-Replayed", first)

        # Replay returns same payload and status with X-Idempotent-Replayed: true
        replay = client.post("/api/users/", payload, format="json", HTTP_IDEMPOTENCY_KEY="key-user-1")
        self.assertEqual(replay.status_code, status.HTTP_201_CREATED)
        self.assertEqual(replay["X-Idempotent-Replayed"], "true")
        self.assertEqual(replay.json()["id"], first.json()["id"])
        self.assertEqual(User.objects.count(), 1)

        # Different payload with same key -> 409 Conflict
        diff_payload = {**payload, "email": "other@example.com", "phone": "+15556000002"}
        conflict_payload = client.post(
            "/api/users/", diff_payload, format="json", HTTP_IDEMPOTENCY_KEY="key-user-1"
        )
        self.assertEqual(conflict_payload.status_code, status.HTTP_409_CONFLICT)

        # Different path with same key -> 409 Conflict
        conflict_path = client.post(
            "/api/tags/", {"name": "idem-tag"}, format="json", HTTP_IDEMPOTENCY_KEY="key-user-1"
        )
        self.assertEqual(conflict_path.status_code, status.HTTP_409_CONFLICT)

        # Different method with same key -> 409 Conflict
        conflict_method = client.put(
            f"/api/users/{first.json()['id']}/",
            payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-user-1",
        )
        self.assertEqual(conflict_method.status_code, status.HTTP_409_CONFLICT)

        # Idempotent PUT replay on Document
        from workspaces.models import Workspace
        from documents.models import Document, DocumentVersion

        owner = User.objects.get(id=first.json()["id"])
        ws = Workspace.objects.create(name="Idem Put WS", owner=owner)
        doc = Document.objects.create(
            title="Idem Put Doc",
            content="v1",
            workspace=ws,
            created_by=owner,
        )
        put_payload = {"title": "Idem Put Doc", "content": "v2"}
        put1 = client.put(
            f"/api/documents/{doc.id}/",
            put_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="put-doc-key-1",
        )
        self.assertEqual(put1.status_code, status.HTTP_200_OK)
        put2 = client.put(
            f"/api/documents/{doc.id}/",
            put_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="put-doc-key-1",
        )
        self.assertEqual(put2.status_code, status.HTTP_200_OK)
        self.assertEqual(put2["X-Idempotent-Replayed"], "true")
        self.assertEqual(DocumentVersion.objects.filter(document=doc).count(), 2)

    def test_in_flight_idempotency_record_returns_409(self) -> None:
        client = APIClient()
        payload = {"name": "inflight-tag"}
        from core.middleware import IdempotencyMiddleware

        req_hash = IdempotencyMiddleware._compute_request_hash(
            "POST", "/api/tags", b'{"name":"inflight-tag"}'
        )
        IdempotencyRecord.objects.create(
            idempotency_key="inflight-key",
            method="POST",
            path="/api/tags",
            request_hash=req_hash,
            is_completed=False,
        )
        resp = client.post(
            "/api/tags/", payload, format="json", HTTP_IDEMPOTENCY_KEY="inflight-key"
        )
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("in progress", resp.json()["error"].lower())

    def test_unhandled_exception_clears_incomplete_idempotency_lock(self) -> None:
        client = APIClient()
        payload = {
            "first_name": "Retry",
            "last_name": "Safe",
            "email": "retrysafe@example.com",
            "phone": "+15556000009",
        }
        with patch("users.serializers.UserSerializer.create", side_effect=RuntimeError("Boom")):
            with self.assertRaises(RuntimeError):
                client.post(
                    "/api/users/",
                    payload,
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="retry-after-crash",
                )

        self.assertEqual(
            IdempotencyRecord.objects.filter(idempotency_key="retry-after-crash").count(),
            0,
        )

        # Subsequent retry now succeeds cleanly
        retry = client.post(
            "/api/users/",
            payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="retry-after-crash",
        )
        self.assertEqual(retry.status_code, status.HTTP_201_CREATED)

    def test_concurrent_identical_post_with_idempotency_key_creates_single_row(self) -> None:
        payload = {
            "first_name": "Race",
            "last_name": "Test",
            "email": "racetest@example.com",
            "phone": "+15556000077",
        }

        def send_req(_idx: int) -> tuple[int, str | None]:
            connections.close_all()
            client = APIClient()
            resp = client.post(
                "/api/users/",
                payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY="concurrent-user-key",
            )
            connections.close_all()
            return resp.status_code, resp.get("X-Idempotent-Replayed")

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(send_req, range(5)))

        self.assertEqual(User.objects.filter(email="racetest@example.com").count(), 1)
        fresh_creates = [r for r in results if r == (201, None)]
        self.assertEqual(len(fresh_creates), 1)
        self.assertTrue(
            all(code == 409 or (code == 201 and replayed in (None, "true")) for code, replayed in results)
        )
