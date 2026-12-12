from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from audit.models import AuditLog
from documents.models import Document
from users.models import User
from workspaces.models import Workspace


class AuditLogAPITests(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.actor1 = User.objects.create(
            first_name="Actor",
            last_name="One",
            email="actor1@example.com",
            phone="+15555000001",
        )
        self.actor2 = User.objects.create(
            first_name="Actor",
            last_name="Two",
            email="actor2@example.com",
            phone="+15555000002",
        )
        self.ws = Workspace.objects.create(name="Audit WS", owner=self.actor1)

    def test_audit_log_filtering_by_actor_and_date_range(self) -> None:
        doc1 = Document.objects.create(
            title="Audit Doc 1",
            content="v1",
            workspace=self.ws,
            created_by=self.actor1,
        )
        Document.objects.create(
            title="Audit Doc 2",
            content="v1",
            workspace=self.ws,
            created_by=self.actor2,
        )

        # Backdate doc1's audit log for date-range filter testing
        old_time = timezone.now() - timedelta(days=5)
        AuditLog.objects.filter(object_id=str(doc1.id)).update(timestamp=old_time)

        actor1_logs = self.client.get(f"/api/audit-logs/?actor={self.actor1.id}")
        self.assertEqual(actor1_logs.status_code, status.HTTP_200_OK)
        self.assertEqual(len(actor1_logs.json()), 1)
        self.assertEqual(actor1_logs.json()[0]["object_id"], str(doc1.id))

        today = timezone.now().date().isoformat()
        recent_logs = self.client.get(
            f"/api/audit-logs/?start_date={today}&end_date={today}"
        )
        self.assertEqual(recent_logs.status_code, status.HTTP_200_OK)
        self.assertEqual(len(recent_logs.json()), 1)
        self.assertEqual(recent_logs.json()[0]["actor"], str(self.actor2.id))

        bad_actor = self.client.get("/api/audit-logs/?actor=not-a-uuid")
        self.assertEqual(bad_actor.status_code, status.HTTP_400_BAD_REQUEST)

        bad_date = self.client.get("/api/audit-logs/?start_date=not-a-date")
        self.assertEqual(bad_date.status_code, status.HTTP_400_BAD_REQUEST)
