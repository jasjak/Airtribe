import uuid

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from comments.models import Comment
from documents.models import Document
from users.models import User
from workspaces.models import Workspace


class CommentAPITests(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.user = User.objects.create(
            first_name="Comment",
            last_name="Author",
            email="commenter@example.com",
            phone="+15554000001",
        )
        self.ws = Workspace.objects.create(name="Comment WS", owner=self.user)
        self.doc = Document.objects.create(
            title="Thread Doc",
            content="Discussion content",
            workspace=self.ws,
            created_by=self.user,
        )
        self.other_doc = Document.objects.create(
            title="Other Doc",
            content="Other content",
            workspace=self.ws,
            created_by=self.user,
        )

    def test_threaded_comments_and_constant_query_count(self) -> None:
        top_resp = self.client.post(
            "/api/comments/",
            {
                "document": str(self.doc.id),
                "author": str(self.user.id),
                "content": "Top-level comment",
            },
            format="json",
        )
        self.assertEqual(top_resp.status_code, status.HTTP_201_CREATED)
        top_id = top_resp.json()["id"]

        for idx in range(5):
            reply_resp = self.client.post(
                "/api/comments/",
                {
                    "document": str(self.doc.id),
                    "author": str(self.user.id),
                    "content": f"Reply {idx}",
                    "parent": top_id,
                },
                format="json",
            )
            self.assertEqual(reply_resp.status_code, status.HTTP_201_CREATED)

        with self.assertNumQueries(3):
            list_resp = self.client.get(f"/api/comments/?document={self.doc.id}")

        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        threads = list_resp.json()
        self.assertEqual(len(threads), 1)
        self.assertEqual(len(threads[0]["replies"]), 5)

    def test_cross_document_parent_comment_rejected(self) -> None:
        other_comment = Comment.objects.create(
            document=self.other_doc,
            author=self.user,
            content="Comment on another doc",
        )
        resp = self.client.post(
            "/api/comments/",
            {
                "document": str(self.doc.id),
                "author": str(self.user.id),
                "content": "Cross doc reply",
                "parent": str(other_comment.id),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", resp.json())

    def test_comments_list_query_param_validation(self) -> None:
        missing = self.client.get("/api/comments/")
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)

        malformed = self.client.get("/api/comments/?document=invalid-uuid")
        self.assertEqual(malformed.status_code, status.HTTP_400_BAD_REQUEST)

        unknown = self.client.get(f"/api/comments/?document={uuid.uuid4()}")
        self.assertEqual(unknown.status_code, status.HTTP_404_NOT_FOUND)
