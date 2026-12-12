import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from django.conf import settings
from django.test import LiveServerTestCase


class PostmanCollectionE2ETests(LiveServerTestCase):
    """Execute every request in postman_collection.json sequentially against a live HTTP server."""

    host = "127.0.0.1"
    VAR_PATTERN = re.compile(r"\{\{([a-zA-Z0-9_]+)\}\}")
    STATUS_PATTERN = re.compile(r"pm\.response\.to\.have\.status\((\d+)\)")
    SET_VAR_PATTERN = re.compile(r"pm\.collectionVariables\.set\('([^']+)',\s*data\.id\)")

    def _substitute(self, text: str, variables: dict[str, str]) -> str:
        def replace(match: re.Match[str]) -> str:
            key = match.group(1)
            self.assertIn(key, variables, f"Missing Postman variable '{key}'")
            return variables[key]

        return self.VAR_PATTERN.sub(replace, text)

    def test_postman_collection_runs_end_to_end_in_sequence(self) -> None:
        collection_path = Path(settings.BASE_DIR) / "postman_collection.json"
        self.assertTrue(collection_path.is_file(), "postman_collection.json must exist at root")

        collection = json.loads(collection_path.read_text(encoding="utf-8"))
        variables = {item["key"]: item["value"] for item in collection.get("variable", [])}
        variables["base_url"] = self.live_server_url

        folder_names = [folder["name"] for folder in collection["item"]]
        self.assertEqual(
            folder_names,
            ["Users", "Workspaces", "Documents", "Comments", "Tags", "Audit Logs"],
        )

        executed_count = 0
        for folder in collection["item"]:
            for entry in folder["item"]:
                req_spec = entry["request"]
                method = req_spec["method"].upper()
                url = self._substitute(req_spec["url"]["raw"], variables)
                headers = {
                    h["key"]: self._substitute(h["value"], variables)
                    for h in req_spec.get("header", [])
                    if not h.get("disabled")
                }
                headers["Connection"] = "close"

                body_bytes = None
                if "body" in req_spec and req_spec["body"].get("raw"):
                    body_text = self._substitute(req_spec["body"]["raw"], variables)
                    body_bytes = body_text.encode("utf-8")

                request = urllib.request.Request(
                    url=url,
                    data=body_bytes,
                    headers=headers,
                    method=method,
                )
                try:
                    with urllib.request.urlopen(request, timeout=5) as resp:
                        status_code = resp.status
                        payload = json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as err:
                    self.fail(
                        f"Request '{entry['name']}' ({method} {url}) failed with "
                        f"HTTP {err.code}: {err.read().decode('utf-8', errors='replace')}"
                    )

                script_lines = "\n".join(
                    "\n".join(event["script"]["exec"])
                    for event in entry.get("event", [])
                    if event.get("listen") == "test"
                )
                status_match = self.STATUS_PATTERN.search(script_lines)
                self.assertIsNotNone(
                    status_match,
                    f"Postman test script missing status assertion in '{entry['name']}'",
                )
                expected_status = int(status_match.group(1))
                self.assertEqual(
                    status_code,
                    expected_status,
                    f"Request '{entry['name']}' returned {status_code}, expected {expected_status}",
                )

                for var_name in self.SET_VAR_PATTERN.findall(script_lines):
                    self.assertIn("id", payload, f"Response missing 'id' for '{var_name}'")
                    variables[var_name] = str(payload["id"])

                executed_count += 1

        self.assertGreaterEqual(executed_count, 17)
        for required_var in (
            "user_id",
            "member_user_id",
            "workspace_id",
            "document_id",
            "comment_id",
            "tag_id",
        ):
            self.assertTrue(variables.get(required_var), f"{required_var} was not captured")
