import uuid

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from users.models import User


class UserAPITests(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()

    def test_create_and_retrieve_user(self) -> None:
        payload = {
            "first_name": "Alice",
            "last_name": "Morgan",
            "email": "Alice.Morgan@Example.com",
            "phone": "+15550001111",
        }
        resp = self.client.post("/api/users/", payload, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        user_id = uuid.UUID(data["id"])
        self.assertEqual(data["email"], "alice.morgan@example.com")
        self.assertEqual(data["full_name"], "Alice Morgan")

        get_resp = self.client.get(f"/api/users/{user_id}/")
        self.assertEqual(get_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(get_resp.json()["id"], str(user_id))

    def test_duplicate_email_and_phone_return_409(self) -> None:
        User.objects.create(
            first_name="Bob",
            last_name="Stone",
            email="bob@example.com",
            phone="+15550002222",
        )

        dup_email_resp = self.client.post(
            "/api/users/",
            {
                "first_name": "Bobby",
                "last_name": "Stone",
                "email": "BOB@example.com",
                "phone": "+15550003333",
            },
            format="json",
        )
        self.assertEqual(dup_email_resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", dup_email_resp.json())

        dup_phone_resp = self.client.post(
            "/api/users/",
            {
                "first_name": "Bobby",
                "last_name": "Stone",
                "email": "bobby@example.com",
                "phone": "+15550002222",
            },
            format="json",
        )
        self.assertEqual(dup_phone_resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", dup_phone_resp.json())

    def test_malformed_uuid_and_missing_user_errors(self) -> None:
        bad_uuid = self.client.get("/api/users/not-a-valid-uuid/")
        self.assertIn(bad_uuid.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND))
        self.assertIn("error", bad_uuid.json())

        missing = self.client.get(f"/api/users/{uuid.uuid4()}/")
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", missing.json())
