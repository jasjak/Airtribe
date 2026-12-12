import uuid
from unittest.mock import patch

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from comments.models import Comment
from documents.models import Document
from users.models import User
from workspaces.models import Workspace, WorkspaceMember


class WorkspaceAPITests(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.owner = User.objects.create(
            first_name="Owner",
            last_name="User",
            email="owner@example.com",
            phone="+15551000001",
        )
        self.member = User.objects.create(
            first_name="Editor",
            last_name="User",
            email="editor@example.com",
            phone="+15551000002",
        )

    def test_create_workspace_auto_adds_owner_as_admin(self) -> None:
        resp = self.client.post(
            "/api/workspaces/",
            {"name": "Engineering Specs", "owner": str(self.owner.id)},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertEqual(data["member_count"], 1)

        membership = WorkspaceMember.objects.get(
            workspace_id=data["id"],
            user_id=self.owner.id,
        )
        self.assertEqual(membership.role, WorkspaceMember.Role.ADMIN)

    def test_orm_workspace_create_also_adds_owner_as_admin(self) -> None:
        ws = Workspace.objects.create(name="ORM Created WS", owner=self.owner)
        self.assertTrue(
            WorkspaceMember.objects.filter(
                workspace=ws,
                user=self.owner,
                role=WorkspaceMember.Role.ADMIN,
            ).exists()
        )

    def test_workspace_atomic_rollback_on_member_failure(self) -> None:
        with patch.object(
            WorkspaceMember.objects,
            "create",
            side_effect=RuntimeError("Simulated failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    "/api/workspaces/",
                    {"name": "Rollback Space", "owner": str(self.owner.id)},
                    format="json",
                )

        self.assertEqual(Workspace.objects.count(), 0)
        self.assertEqual(WorkspaceMember.objects.count(), 0)

    def test_add_list_duplicate_and_inactive_workspace_members(self) -> None:
        ws_resp = self.client.post(
            "/api/workspaces/",
            {"name": "Product", "owner": str(self.owner.id)},
            format="json",
        )
        ws_id = ws_resp.json()["id"]

        add_resp = self.client.post(
            f"/api/workspaces/{ws_id}/members/",
            {"user": str(self.member.id), "role": WorkspaceMember.Role.EDITOR},
            format="json",
        )
        self.assertEqual(add_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(add_resp.json()["role"], "editor")

        dup_resp = self.client.post(
            f"/api/workspaces/{ws_id}/members/",
            {"user": str(self.member.id), "role": WorkspaceMember.Role.VIEWER},
            format="json",
        )
        self.assertEqual(dup_resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", dup_resp.json())

        list_resp = self.client.get(f"/api/workspaces/{ws_id}/members/")
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_resp.json()), 2)

        detail_resp = self.client.get(f"/api/workspaces/{ws_id}/")
        self.assertEqual(detail_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_resp.json()["member_count"], 2)

        inactive_ws = Workspace.objects.create(
            name="Archived Workspace",
            owner=self.owner,
            is_active=False,
        )
        inactive_resp = self.client.post(
            f"/api/workspaces/{inactive_ws.id}/members/",
            {"user": str(self.member.id), "role": WorkspaceMember.Role.VIEWER},
            format="json",
        )
        self.assertEqual(inactive_resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", inactive_resp.json())

    def test_workspace_summary_counts(self) -> None:
        ws_resp = self.client.post(
            "/api/workspaces/",
            {"name": "Platform", "owner": str(self.owner.id)},
            format="json",
        )
        ws_id = ws_resp.json()["id"]
        self.client.post(
            f"/api/workspaces/{ws_id}/members/",
            {"user": str(self.member.id), "role": WorkspaceMember.Role.VIEWER},
            format="json",
        )
        doc1 = Document.objects.create(
            title="Doc 1",
            content="Content 1",
            workspace_id=ws_id,
            created_by=self.owner,
        )
        doc2 = Document.objects.create(
            title="Doc 2",
            content="Content 2",
            workspace_id=ws_id,
            created_by=self.member,
        )
        Comment.objects.create(document=doc1, author=self.owner, content="C1")
        Comment.objects.create(document=doc1, author=self.member, content="C2")
        Comment.objects.create(document=doc2, author=self.owner, content="C3")

        summary_resp = self.client.get(f"/api/workspaces/{ws_id}/summary/")
        self.assertEqual(summary_resp.status_code, status.HTTP_200_OK)
        summary = summary_resp.json()
        self.assertEqual(summary["document_count"], 2)
        self.assertEqual(summary["member_count"], 2)
        self.assertEqual(summary["total_comments"], 3)

    def test_workspace_bad_uuid_and_missing_fk(self) -> None:
        self.assertIn(
            self.client.get("/api/workspaces/bad-uuid/").status_code,
            (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND),
        )
        self.assertEqual(
            self.client.post(
                "/api/workspaces/",
                {"name": "Ghost", "owner": str(uuid.uuid4())},
                format="json",
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )
