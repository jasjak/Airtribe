from datetime import date, timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from . import ai
from .idempotency import clear_idempotency_store
from .models import Task


class TaskAPITestCase(APITestCase):
    """Integration tests running against Docker PostgreSQL."""

    def setUp(self) -> None:
        clear_idempotency_store()

    def tearDown(self) -> None:
        clear_idempotency_store()

    def assertErrorShape(
        self,
        response,
        expected_status: int,
        expected_code: str | None = None,
    ) -> dict:
        self.assertEqual(response.status_code, expected_status, response.content)
        data = response.json()
        self.assertIn("error", data)
        error = data["error"]
        self.assertIsInstance(error.get("code"), str)
        self.assertTrue(error["code"])
        self.assertIsInstance(error.get("message"), str)
        self.assertTrue(error["message"])
        self.assertIsInstance(error.get("details"), list)
        for detail in error["details"]:
            self.assertIsInstance(detail, dict)
            self.assertIsInstance(detail.get("field"), str)
            self.assertIsInstance(detail.get("issue"), str)
        if expected_code is not None:
            self.assertEqual(error["code"], expected_code)
        return error

    def test_crud_lifecycle(self) -> None:
        create_resp = self.client.post(
            "/api/tasks/",
            {
                "title": "Prepare sprint demo",
                "description": "Gather slides and verify staging environment",
                "due_date": "2026-12-15",
                "priority": "high",
                "recurrence": "weekly",
            },
            format="json",
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        created = create_resp.json()
        task_id = created["id"]
        self.assertEqual(created["title"], "Prepare sprint demo")
        self.assertEqual(created["completed"], False)
        self.assertEqual(created["priority"], "high")
        self.assertEqual(created["due_date"], "2026-12-15")
        self.assertEqual(created["recurrence"], "weekly")
        self.assertEqual(created["subtasks"], [])

        get_resp = self.client.get(f"/api/tasks/{task_id}/")
        self.assertEqual(get_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(get_resp.json()["id"], task_id)

        list_resp = self.client.get("/api/tasks/")
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(list_resp.json()["count"], 1)

        patch_resp = self.client.patch(
            f"/api/tasks/{task_id}/",
            {"completed": True, "priority": "low"},
            format="json",
        )
        self.assertEqual(patch_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(patch_resp.json()["completed"])
        self.assertEqual(patch_resp.json()["priority"], "low")

        put_resp = self.client.put(
            f"/api/tasks/{task_id}/",
            {
                "title": "Updated demo",
                "description": "Updated description",
                "completed": False,
                "due_date": None,
                "priority": "medium",
                "recurrence": None,
            },
            format="json",
        )
        self.assertEqual(put_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(put_resp.json()["title"], "Updated demo")
        self.assertIsNone(put_resp.json()["due_date"])

        del_resp = self.client.delete(f"/api/tasks/{task_id}/")
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(Task.objects.count(), 0)

    def test_missing_id_returns_standard_404(self) -> None:
        for method, url in [
            ("get", "/api/tasks/999999/"),
            ("put", "/api/tasks/999999/"),
            ("patch", "/api/tasks/999999/"),
            ("delete", "/api/tasks/999999/"),
            ("get", "/api/tasks/abc/"),
            ("get", "/api/tasks/99999999999999999999999999/"),
            ("get", "/api/tasks/999999/subtasks/"),
            ("post", "/api/tasks/999999/subtasks/"),
            ("post", "/api/tasks/999999/breakdown/"),
        ]:
            resp = getattr(self.client, method)(
                url,
                {"title": "X", "description": "Y"} if method in ("put", "patch", "post") else None,
                format="json",
            )
            self.assertErrorShape(resp, status.HTTP_404_NOT_FOUND, "NOT_FOUND")

    def test_empty_and_whitespace_title_and_description_rejected(self) -> None:
        for payload in [
            {"title": "", "description": "Valid"},
            {"title": "   \t\n ", "description": "Valid"},
            {"title": "Valid", "description": ""},
            {"title": "Valid", "description": "   "},
            {"description": "Missing title"},
            {"title": "Missing description"},
            {"title": 123, "description": "Non-string title"},
            {"title": "Valid", "description": ["not", "a", "string"]},
        ]:
            resp = self.client.post("/api/tasks/", payload, format="json")
            self.assertErrorShape(resp, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR")

        task = Task.objects.create(title="Valid", description="Valid")
        patch_resp = self.client.patch(
            f"/api/tasks/{task.id}/",
            {"title": "   "},
            format="json",
        )
        self.assertErrorShape(patch_resp, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR")

    def test_non_boolean_completed_rejected(self) -> None:
        for bad_completed in ["abc", 2, 1, 0, "true", "false", None, []]:
            resp = self.client.post(
                "/api/tasks/",
                {
                    "title": "Valid title",
                    "description": "Valid description",
                    "completed": bad_completed,
                },
                format="json",
            )
            error = self.assertErrorShape(
                resp, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR"
            )
            self.assertTrue(any(d["field"] == "completed" for d in error["details"]))

    def test_impossible_and_malformed_due_dates_rejected(self) -> None:
        for bad_date in [
            "2026-02-30",
            "2026-02-29",
            "2026-13-01",
            "2026/02/15",
            "15-02-2026",
            "not-a-date",
            123,
        ]:
            resp = self.client.post(
                "/api/tasks/",
                {
                    "title": "Date check",
                    "description": "Testing strict date validation",
                    "due_date": bad_date,
                },
                format="json",
            )
            error = self.assertErrorShape(
                resp, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR"
            )
            self.assertTrue(any(d["field"] == "due_date" for d in error["details"]))

        leap_resp = self.client.post(
            "/api/tasks/",
            {
                "title": "Leap day check",
                "description": "2024 is a valid leap year",
                "due_date": "2024-02-29",
            },
            format="json",
        )
        self.assertEqual(leap_resp.status_code, status.HTTP_201_CREATED)

    def test_invalid_priority_rejected(self) -> None:
        for bad_priority in ["urgent", "HIGH", "critical", 1, None]:
            resp = self.client.post(
                "/api/tasks/",
                {
                    "title": "Priority check",
                    "description": "Testing strict priority validation",
                    "priority": bad_priority,
                },
                format="json",
            )
            error = self.assertErrorShape(
                resp, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR"
            )
            self.assertTrue(any(d["field"] == "priority" for d in error["details"]))

    def test_malformed_and_non_dict_json_bodies_return_standard_400(self) -> None:
        malformed = self.client.post(
            "/api/tasks/",
            data="{bad json",
            content_type="application/json",
        )
        self.assertErrorShape(malformed, status.HTTP_400_BAD_REQUEST, "INVALID_JSON")

        for url in ["/api/tasks/", "/api/tasks/from-text/"]:
            list_body = self.client.post(url, data=["unexpected"], format="json")
            self.assertErrorShape(list_body, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR")

    def test_from_text_tomorrow_today_and_recurring_ordinal(self) -> None:
        today = timezone.localdate()

        resp_tomorrow = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Buy groceries tomorrow"},
            format="json",
        )
        self.assertEqual(resp_tomorrow.status_code, status.HTTP_201_CREATED)
        data_tomorrow = resp_tomorrow.json()
        self.assertEqual(data_tomorrow["title"], "Buy groceries")
        self.assertEqual(data_tomorrow["due_date"], (today + timedelta(days=1)).isoformat())

        resp_rent = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Remind me to pay rent on the 1st of every month"},
            format="json",
        )
        self.assertEqual(resp_rent.status_code, status.HTTP_201_CREATED)
        data_rent = resp_rent.json()
        self.assertEqual(data_rent["title"], "Pay rent")
        self.assertEqual(data_rent["recurrence"], "monthly")
        self.assertIsNotNone(data_rent["due_date"])
        self.assertTrue(data_rent["due_date"].endswith("-01"))

    def test_parse_task_text_direct_dates_and_recurrence(self) -> None:
        fixed_today = date(2026, 11, 27)
        parsed_1st = ai.parse_task_text(
            "Remind me to pay rent on the 1st of every month",
            today=fixed_today,
        )
        self.assertEqual(parsed_1st["due_date"], "2026-12-01")
        self.assertEqual(parsed_1st["recurrence"], "monthly")
        self.assertEqual(parsed_1st["title"], "Pay rent")

        parsed_same_day = ai.parse_task_text(
            "Pay rent on the 1st of every month",
            today=date(2026, 12, 1),
        )
        self.assertEqual(parsed_same_day["due_date"], "2026-12-01")

        parsed_31st = ai.parse_task_text("Close ledger on the 31st", today=fixed_today)
        self.assertEqual(parsed_31st["due_date"], "2026-12-31")

        parsed_invalid_ordinal = ai.parse_task_text("Ignore 35th ordinal", today=fixed_today)
        self.assertIsNone(parsed_invalid_ordinal["due_date"])

        parsed_28th = ai.parse_task_text("Submit invoice on the 28th", today=fixed_today)
        self.assertEqual(parsed_28th["due_date"], "2026-11-28")

        parsed_weekly = ai.parse_task_text("Urgent: sync with team every week", today=fixed_today)
        self.assertEqual(parsed_weekly["recurrence"], "weekly")
        self.assertEqual(parsed_weekly["priority"], "high")

        parsed_daily = ai.parse_task_text("Run backups every day", today=fixed_today)
        self.assertEqual(parsed_daily["recurrence"], "daily")

        parsed_yearly = ai.parse_task_text("Renew domain every year", today=fixed_today)
        self.assertEqual(parsed_yearly["recurrence"], "yearly")

    def test_from_text_invalid_input_returns_400(self) -> None:
        for bad_payload in [{}, {"text": ""}, {"text": "   "}, {"text": 123}]:
            resp = self.client.post("/api/tasks/from-text/", bad_payload, format="json")
            self.assertErrorShape(resp, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR")

    @patch("tasks.ai.parse_task_text", side_effect=RuntimeError("Upstream AI timeout"))
    def test_from_text_parser_exception_returns_502_without_saving(self, _mock) -> None:
        resp = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Pay rent tomorrow"},
            format="json",
        )
        self.assertErrorShape(resp, status.HTTP_502_BAD_GATEWAY, "AI_PARSER_ERROR")
        self.assertEqual(Task.objects.count(), 0)

    @patch(
        "tasks.ai.parse_task_text",
        return_value={"title": "   ", "description": "Valid desc", "due_date": None},
    )
    def test_from_text_bad_parser_output_returns_502_with_zero_rows(self, _mock) -> None:
        resp = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Pay rent tomorrow"},
            format="json",
        )
        self.assertErrorShape(resp, status.HTTP_502_BAD_GATEWAY, "AI_OUTPUT_INVALID")
        self.assertEqual(Task.objects.count(), 0)

    @override_settings(USE_LLM=True, LLM_API_KEY="")
    def test_from_text_missing_llm_api_key_returns_503(self) -> None:
        resp = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Pay rent tomorrow"},
            format="json",
        )
        self.assertErrorShape(resp, status.HTTP_503_SERVICE_UNAVAILABLE, "LLM_UNAVAILABLE")
        self.assertEqual(Task.objects.count(), 0)

    @override_settings(USE_LLM=False, LLM_API_KEY="")
    def test_from_text_explicit_use_llm_without_key_returns_503(self) -> None:
        resp = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Pay rent tomorrow", "use_llm": True},
            format="json",
        )
        self.assertErrorShape(resp, status.HTTP_503_SERVICE_UNAVAILABLE, "LLM_UNAVAILABLE")

    def test_subtasks_crud_depth_guard_and_cascade_delete(self) -> None:
        parent = Task.objects.create(title="Launch v1", description="Ship initial API")
        other_root = Task.objects.create(title="Other root", description="Another parent")

        sub_resp = self.client.post(
            f"/api/tasks/{parent.id}/subtasks/",
            {"title": "Write docs", "description": "Add OpenAPI spec", "priority": "high"},
            format="json",
        )
        self.assertEqual(sub_resp.status_code, status.HTTP_201_CREATED)
        subtask_id = sub_resp.json()["id"]
        self.assertEqual(sub_resp.json()["parent"], parent.id)

        list_sub_resp = self.client.get(f"/api/tasks/{parent.id}/subtasks/")
        self.assertEqual(list_sub_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_sub_resp.json()), 1)
        self.assertEqual(list_sub_resp.json()[0]["id"], subtask_id)

        nested_resp = self.client.post(
            f"/api/tasks/{subtask_id}/subtasks/",
            {"title": "Nested", "description": "Should fail"},
            format="json",
        )
        self.assertErrorShape(
            nested_resp, status.HTTP_400_BAD_REQUEST, "SUBTASK_DEPTH_EXCEEDED"
        )

        nested_bd = self.client.post(f"/api/tasks/{subtask_id}/breakdown/", {}, format="json")
        self.assertErrorShape(
            nested_bd, status.HTTP_400_BAD_REQUEST, "SUBTASK_DEPTH_EXCEEDED"
        )

        nested_direct = self.client.post(
            "/api/tasks/",
            {"title": "Nested direct", "description": "Should fail", "parent": subtask_id},
            format="json",
        )
        self.assertErrorShape(
            nested_direct, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR"
        )

        reparent_resp = self.client.patch(
            f"/api/tasks/{parent.id}/",
            {"parent": other_root.id},
            format="json",
        )
        self.assertErrorShape(
            reparent_resp, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR"
        )

        del_resp = self.client.delete(f"/api/tasks/{parent.id}/")
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Task.objects.filter(id=parent.id).exists())
        self.assertFalse(Task.objects.filter(id=subtask_id).exists())
        self.assertTrue(Task.objects.filter(id=other_root.id).exists())

    def test_breakdown_conjunctions_and_templates(self) -> None:
        conj_task = Task.objects.create(
            title="Design schema, implement endpoints and write tests",
            description="Complete API feature",
            priority="high",
            due_date=date(2026, 12, 20),
        )
        resp1 = self.client.post(f"/api/tasks/{conj_task.id}/breakdown/", {}, format="json")
        self.assertEqual(resp1.status_code, status.HTTP_201_CREATED)
        subtasks1 = resp1.json()["subtasks"]
        self.assertEqual(len(subtasks1), 3)
        self.assertEqual(
            [s["title"] for s in subtasks1],
            ["Design schema", "Implement endpoints", "Write tests"],
        )
        self.assertTrue(all(s["parent"] == conj_task.id for s in subtasks1))

        simple_task = Task.objects.create(
            title="Refactor authentication",
            description="Clean up middleware",
        )
        resp2 = self.client.post(f"/api/tasks/{simple_task.id}/breakdown/", {}, format="json")
        self.assertEqual(resp2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(resp2.json()["subtasks"]), 3)

    @patch(
        "tasks.ai.break_down_task",
        return_value=[
            {"title": "Valid step 1", "description": "Valid description"},
            {"title": "", "description": "Invalid empty title"},
        ],
    )
    def test_breakdown_atomic_rollback_when_one_item_fails(self, _mock) -> None:
        parent = Task.objects.create(title="Atomic test", description="Rollback check")
        resp = self.client.post(f"/api/tasks/{parent.id}/breakdown/", {}, format="json")
        self.assertErrorShape(resp, status.HTTP_502_BAD_GATEWAY, "AI_OUTPUT_INVALID")
        self.assertEqual(parent.subtasks.count(), 0)

    def test_idempotency_create_replay_conflict_and_failed_request_not_cached(self) -> None:
        bad_resp = self.client.post(
            "/api/tasks/",
            {"title": "", "description": "Invalid"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-create-1",
        )
        self.assertErrorShape(bad_resp, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR")

        payload = {"title": "Idempotent task", "description": "Created once"}
        resp1 = self.client.post(
            "/api/tasks/",
            payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-create-1",
        )
        self.assertEqual(resp1.status_code, status.HTTP_201_CREATED)

        resp2 = self.client.post(
            "/api/tasks/",
            {"description": "Created once", "title": "Idempotent task"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-create-1",
        )
        self.assertEqual(resp2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp1.json(), resp2.json())
        self.assertEqual(Task.objects.count(), 1)

        conflict_resp = self.client.post(
            "/api/tasks/",
            {"title": "Different task", "description": "Different body"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-create-1",
        )
        self.assertErrorShape(
            conflict_resp,
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "IDEMPOTENCY_CONFLICT",
        )
        self.assertEqual(Task.objects.count(), 1)

    @patch(
        "tasks.ai.parse_task_text",
        return_value={
            "title": "Pay rent",
            "description": "Pay rent tomorrow",
            "due_date": "2026-11-28",
            "recurrence": None,
            "priority": "medium",
        },
    )
    def test_idempotency_from_text_does_not_rerun_parser(self, mock_parser) -> None:
        r1 = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Pay rent tomorrow"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-from-text-1",
        )
        r2 = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Pay rent tomorrow"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-from-text-1",
        )
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r1.json(), r2.json())
        self.assertEqual(mock_parser.call_count, 1)
        self.assertEqual(Task.objects.count(), 1)

    @patch(
        "tasks.ai.break_down_task",
        return_value=[
            {"title": "Step A", "description": "Desc A"},
            {"title": "Step B", "description": "Desc B"},
        ],
    )
    def test_idempotency_breakdown_does_not_duplicate_subtasks(self, mock_bd) -> None:
        parent = Task.objects.create(title="Big task", description="Break me down")
        r1 = self.client.post(
            f"/api/tasks/{parent.id}/breakdown/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-breakdown-1",
        )
        r2 = self.client.post(
            f"/api/tasks/{parent.id}/breakdown/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-breakdown-1",
        )
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r1.json(), r2.json())
        self.assertEqual(mock_bd.call_count, 1)
        self.assertEqual(parent.subtasks.count(), 2)

        conflict = self.client.post(
            f"/api/tasks/{parent.id}/breakdown/",
            {"extra": "changed"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="key-breakdown-1",
        )
        self.assertErrorShape(
            conflict,
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "IDEMPOTENCY_CONFLICT",
        )

    def test_combined_filtering_search_ordering_and_pagination(self) -> None:
        target_date = date(2026, 12, 10)
        matching_ids = []
        for idx in range(5):
            t = Task.objects.create(
                title=f"Invoice task {idx}",
                description="Quarterly billing audit",
                completed=False,
                priority="high",
                due_date=target_date,
            )
            matching_ids.append(t.id)

        Task.objects.create(
            title="Invoice completed",
            description="Quarterly billing audit",
            completed=True,
            priority="high",
            due_date=target_date,
        )
        Task.objects.create(
            title="Invoice low priority",
            description="Quarterly billing audit",
            completed=False,
            priority="low",
            due_date=target_date,
        )
        Task.objects.create(
            title="Invoice wrong date",
            description="Quarterly billing audit",
            completed=False,
            priority="high",
            due_date=date(2026, 12, 11),
        )
        Task.objects.create(
            title="Unrelated task",
            description="Gardening",
            completed=False,
            priority="high",
            due_date=target_date,
        )

        resp = self.client.get(
            "/api/tasks/",
            {
                "completed": "false",
                "priority": "high",
                "due_date": "2026-12-10",
                "search": "invoice",
                "ordering": "-id",
                "page": 2,
                "page_size": 2,
            },
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        body = resp.json()
        self.assertEqual(body["count"], 5)
        self.assertIsNotNone(body["next"])
        self.assertIsNotNone(body["previous"])
        returned_ids = [item["id"] for item in body["results"]]
        self.assertEqual(returned_ids, [matching_ids[2], matching_ids[1]])

    def test_parent_filter_and_query_count_bounded(self) -> None:
        parent = Task.objects.create(title="Parent", description="Parent desc")
        for i in range(4):
            Task.objects.create(
                title=f"Child {i}",
                description="Child desc",
                parent=parent,
            )
        resp = self.client.get("/api/tasks/", {"parent": parent.id})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.json()["count"], 4)

        with self.assertNumQueries(3):
            list_resp = self.client.get("/api/tasks/", {"page_size": 10})
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)

    def test_invalid_filter_and_out_of_range_page_return_standard_errors(self) -> None:
        Task.objects.create(title="One", description="Only task")

        for query in [
            {"priority": "invalid"},
            {"due_date": "2026-02-30"},
        ]:
            bad_filter = self.client.get("/api/tasks/", query)
            self.assertErrorShape(bad_filter, status.HTTP_400_BAD_REQUEST, "VALIDATION_ERROR")

        for page_val in [999, "abc"]:
            bad_page = self.client.get("/api/tasks/", {"page": page_val})
            self.assertErrorShape(bad_page, status.HTTP_404_NOT_FOUND, "NOT_FOUND")
