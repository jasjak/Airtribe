from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient


class TagAPITests(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()

    def test_create_tag_and_duplicate_returns_409(self) -> None:
        resp = self.client.post("/api/tags/", {"name": "release-notes"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.json()["name"], "release-notes")

        dup = self.client.post("/api/tags/", {"name": "release-notes"}, format="json")
        self.assertEqual(dup.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", dup.json())
