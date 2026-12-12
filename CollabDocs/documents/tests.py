import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from django.db import connections
from django.test import TestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APIClient

from audit.models import AuditLog
from comments.models import Comment
from documents.models import Document, DocumentVersion
from tags.models import Tag
from users.models import User
from workspaces.models import Workspace


class DocumentAPITests(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.author = User.objects.create(
            first_name="Doc",
            last_name="Author",
            email="docauthor@example.com",
            phone="+15552000001",
        )
        self.editor = User.objects.create(
            first_name="Doc",
            last_name="Editor",
            email="doceditor@example.com",
            phone="+15552000002",
        )
        self.workspace = Workspace.objects.create(
            name="Docs Workspace",
            owner=self.author,
        )

    def test_create_and_update_document_versioning_and_audit_logs(self) -> None:
        create_resp = self.client.post(
            "/api/documents/",
            {
                "title": "Architecture Spec",
                "content": "Initial draft content.",
                "workspace": str(self.workspace.id),
                "created_by": str(self.author.id),
                "status": Document.Status.DRAFT,
            },
            format="json",
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        doc_id = create_resp.json()["id"]
        self.assertEqual(create_resp.json()["version_count"], 1)

        logs_after_create = AuditLog.objects.filter(object_id=doc_id, model_name="Document")
        self.assertEqual(logs_after_create.count(), 1)
        self.assertEqual(logs_after_create.first().action, "created")
        self.assertEqual(logs_after_create.first().actor_id, self.author.id)

        update_resp = self.client.put(
            f"/api/documents/{doc_id}/",
            {
                "title": "Architecture Spec v2",
                "content": "Updated architecture content.",
                "status": Document.Status.PUBLISHED,
                "saved_by": str(self.editor.id),
            },
            format="json",
        )
        self.assertEqual(update_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(update_resp.json()["version_count"], 2)

        versions_resp = self.client.get(f"/api/documents/{doc_id}/versions/")
        self.assertEqual(versions_resp.status_code, status.HTTP_200_OK)
        versions = versions_resp.json()
        self.assertEqual([v["version_number"] for v in versions], [1, 2])
        self.assertEqual(versions[0]["content"], "Initial draft content.")
        self.assertEqual(versions[1]["content"], "Updated architecture content.")
        self.assertEqual(versions[1]["saved_by"], str(self.editor.id))

        logs = list(
            AuditLog.objects.filter(object_id=doc_id, model_name="Document").order_by("timestamp")
        )
        self.assertEqual([log.action for log in logs], ["created", "updated"])
        self.assertEqual(logs[1].actor_id, self.editor.id)

    def test_document_atomic_rollback_on_version_failure(self) -> None:
        with patch.object(
            DocumentVersion.objects,
            "create",
            side_effect=RuntimeError("Version insert failed"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    "/api/documents/",
                    {
                        "title": "Will Rollback",
                        "content": "Should not persist",
                        "workspace": str(self.workspace.id),
                        "created_by": str(self.author.id),
                    },
                    format="json",
                )

        self.assertEqual(Document.objects.count(), 0)
        self.assertEqual(DocumentVersion.objects.count(), 0)
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_document_filtering_q_search_stats_and_tags(self) -> None:
        doc1 = Document.objects.create(
            title="API Design Guide",
            content="REST principles and idempotency.",
            workspace=self.workspace,
            created_by=self.author,
            status=Document.Status.PUBLISHED,
        )
        doc2 = Document.objects.create(
            title="Onboarding Notes",
            content="PostgreSQL setup steps.",
            workspace=self.workspace,
            created_by=self.editor,
            status=Document.Status.DRAFT,
        )
        tag = Tag.objects.create(name="architecture")

        # Attach by ID and by name idempotently
        tag_resp = self.client.post(
            f"/api/documents/{doc1.id}/tags/",
            {"tags": [str(tag.id), "backend"]},
            format="json",
        )
        self.assertEqual(tag_resp.status_code, status.HTTP_200_OK)
        self.assertEqual({t["name"] for t in tag_resp.json()["tags"]}, {"architecture", "backend"})

        # Re-attaching the same tag is idempotent
        repeat_tag_resp = self.client.post(
            f"/api/documents/{doc1.id}/tags/",
            {"tags": str(tag.id)},
            format="json",
        )
        self.assertEqual(repeat_tag_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(repeat_tag_resp.json()["tags"]), 2)

        # Non-existent tag UUID returns 404
        missing_tag_resp = self.client.post(
            f"/api/documents/{doc1.id}/tags/",
            {"tag_ids": [str(uuid.uuid4())]},
            format="json",
        )
        self.assertEqual(missing_tag_resp.status_code, status.HTTP_404_NOT_FOUND)

        # Filter by workspace, status, tag, and Q search across title or content
        filtered = self.client.get(
            f"/api/documents/?workspace={self.workspace.id}&status=published&tag=architecture&search=idempotency"
        )
        self.assertEqual(filtered.status_code, status.HTTP_200_OK)
        self.assertEqual([d["id"] for d in filtered.json()], [str(doc1.id)])

        title_filtered = self.client.get("/api/documents/?title=Onboarding")
        self.assertEqual(title_filtered.status_code, status.HTTP_200_OK)
        self.assertEqual([d["id"] for d in title_filtered.json()], [str(doc2.id)])

        # Stats endpoint
        doc1.content = "Updated content v2"
        doc1.save(saved_by=self.editor)
        Comment.objects.create(document=doc1, author=self.author, content="Nice doc!")

        stats_resp = self.client.get(f"/api/documents/{doc1.id}/stats/")
        self.assertEqual(stats_resp.status_code, status.HTTP_200_OK)
        stats = stats_resp.json()
        self.assertEqual(stats["version_count"], 2)
        self.assertEqual(stats["comment_count"], 1)
        self.assertEqual(stats["contributor_count"], 2)

    def test_inactive_workspace_rejects_document_creation(self) -> None:
        inactive_ws = Workspace.objects.create(
            name="Inactive",
            owner=self.author,
            is_active=False,
        )
        resp = self.client.post(
            "/api/documents/",
            {
                "title": "Blocked",
                "content": "Cannot create here",
                "workspace": str(inactive_ws.id),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", resp.json())

    def test_document_corner_cases_empty_put_bad_tag_inputs_and_bad_filters(self) -> None:
        doc = Document.objects.create(
            title="Corner Case Doc",
            content="Initial body",
            workspace=self.workspace,
            created_by=self.author,
        )
        self.assertEqual(
            self.client.put(f"/api/documents/{doc.id}/", {}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.put("/api/documents/not-a-uuid/", {"content": "x"}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.post(f"/api/documents/{doc.id}/tags/", {"tags": []}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.post(f"/api/documents/{doc.id}/tags/", {"tags": [None]}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.post(f"/api/documents/{doc.id}/tags/", {"tag_ids": ["bad-uuid"]}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.get("/api/documents/?workspace=bad-uuid").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.get("/api/documents/?status=invalid_status").status_code,
            status.HTTP_400_BAD_REQUEST,
        )


class DocumentConcurrencyTests(TransactionTestCase):
    def test_concurrent_document_updates_create_unique_sequential_versions(self) -> None:
        author = User.objects.create(
            first_name="Conc",
            last_name="Author",
            email="concauthor@example.com",
            phone="+15553000001",
        )
        ws = Workspace.objects.create(name="Concurrent WS", owner=author)
        doc = Document.objects.create(
            title="Shared Doc",
            content="v1",
            workspace=ws,
            created_by=author,
        )

        def update_worker(idx: int) -> int:
            connections.close_all()
            client = APIClient()
            resp = client.put(
                f"/api/documents/{doc.id}/",
                {"title": "Shared Doc", "content": f"concurrent update {idx}"},
                format="json",
            )
            connections.close_all()
            return resp.status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(update_worker, range(4)))

        self.assertEqual(statuses, [200, 200, 200, 200])
        version_numbers = list(
            DocumentVersion.objects.filter(document=doc)
            .order_by("version_number")
            .values_list("version_number", flat=True)
        )
        self.assertEqual(version_numbers, [1, 2, 3, 4, 5])
