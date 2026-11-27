# Task Manager REST API

A production-grade Django + Django REST Framework (DRF) REST API backed by PostgreSQL running in Docker. Supports task CRUD, natural-language task creation, single-level subtasks and atomic task breakdowns, thread-safe idempotent retries, indexed filtering/search/ordering/pagination, strict validation with a unified error schema, automated tests against PostgreSQL, a Postman/Echo API collection, and a hand-written OpenAPI 3.0 specification.

---

## Architecture & Key Design Decisions

- **Docker PostgreSQL 17 (`docker-compose.yml`)**: Persistent database volume, healthcheck (`pg_isready`), and environment-driven configuration in `config/settings.py`.
- **Optimized Queries & Indexing (`tasks/models.py`, `tasks/views.py`)**:
  - B-tree indexes on `priority`, `completed`, `due_date`, `created_at`, and `parent` for `O(log N)` indexed filtering and sorting.
  - `select_related("parent")` and `prefetch_related("subtasks")` on `TaskViewSet` querysets eliminate N+1 query overhead.
- **Unified Error Schema (`tasks/errors.py`)**:
  - Every `400`, `404`, `422`, `502`, `503` (and DRF exception) returns:
    ```json
    {
      "error": {
        "code": "VALIDATION_ERROR",
        "message": "Validation failed",
        "details": [{ "field": "title", "issue": "must not be empty" }]
      }
    }
    ```
- **Swappable Natural-Language Parser (`tasks/ai.py`)**:
  - Version 1 uses deterministic rule-based `datetime` + regex parsing behind a clean interface, validated through `TaskSerializer` before any DB write ("never trust AI output").
- **Thread-Safe Idempotency (`tasks/idempotency.py`)**:
  - Module-level dictionary protected by `threading.Lock` with `O(1)` key lookup and SHA-256 canonical JSON payload digests.
  - Caches **only 2xx responses**, replays identical retries without re-running DB writes or parsers, and returns `422 IDEMPOTENCY_CONFLICT` when a key is reused with a different request body.

---

## Swappable `parse_task_text` Interface

Defined in `tasks/ai.py`:

```python
def parse_task_text(
    text: str,
    today: date | None = None,
    *,
    use_llm: bool = False,
) -> dict[str, Any]:
    """
    Parse natural-language task text into structured Task fields.

    Args:
        text: Non-empty natural-language instruction (e.g. "Pay rent on the 1st of every month").
        today: Optional reference date (defaults to timezone.localdate()) for deterministic testing.
        use_llm: Optional flag to force LLM mode for this call (otherwise reads settings.USE_LLM).

    Returns:
        {
            "title": str,                # Non-empty concise title (<= 255 chars)
            "description": str,          # Non-empty description
            "due_date": str | None,      # ISO "YYYY-MM-DD" string or None
            "recurrence": str | None,    # "daily" | "weekly" | "monthly" | "yearly" | None
            "priority": str,             # "low" | "medium" | "high"
        }

    Raises:
        LLMUnavailableError: When LLM mode is active/requested and LLM_API_KEY is missing/empty (HTTP 503).
        AIParserError: When parsing fails (HTTP 502).
    """
```

To plug in an LLM provider later, implement `_parse_with_llm(text, base_date, api_key)` in `tasks/ai.py` returning the exact same dictionary shape. The view layer (`POST /api/tasks/from-text/`) passes the returned dictionary through `TaskSerializer` before saving, returning `502` with zero rows saved if any field violates schema rules.

---

## Setup Instructions

### 1. Prerequisites
- Python 3.12+
- Docker Desktop running (`docker info`)

### 2. Create Virtual Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
*(On macOS/Linux: `source .venv/bin/activate`)*

### 3. Configure Environment Variables (Optional)
Copy `.env.example` to `.env` if you want to customize settings locally:
```powershell
Copy-Item .env.example .env
```
By default, `config/settings.py` matches `docker-compose.yml`:
- `DB_NAME=tasks_db`
- `DB_USER=taskuser`
- `DB_PASSWORD=taskpass`
- `DB_HOST=127.0.0.1`
- `DB_PORT=5432`

To test/enable optional LLM mode:
```powershell
$env:USE_LLM="True"
$env:LLM_API_KEY="your-api-key-here"
```
If `USE_LLM=True` (or `{"use_llm": true}` is sent in the request) while `LLM_API_KEY` is missing or empty, `POST /api/tasks/from-text/` gracefully returns `503 LLM_UNAVAILABLE` in the unified error schema.

### 4. Start Docker PostgreSQL & Run Migrations
```powershell
docker compose up -d --wait
python manage.py makemigrations
python manage.py migrate
```

### 5. Run the Development Server
```powershell
python manage.py runserver
```
The API is served at `http://127.0.0.1:8000/api/tasks/`.

### 6. Run the Automated Test Suite
```powershell
python manage.py test -v 2
```

---

## API Endpoint Documentation

### Core CRUD
- `GET /api/tasks/` — List tasks (supports filtering, search, ordering, pagination)
- `POST /api/tasks/` — Create task (supports `Idempotency-Key`)
- `GET /api/tasks/{id}/` — Retrieve task
- `PUT /api/tasks/{id}/` — Full update
- `PATCH /api/tasks/{id}/` — Partial update
- `DELETE /api/tasks/{id}/` — Delete task (cascade-deletes all subtasks in PostgreSQL)

#### Example: Create Task (`POST /api/tasks/`)
Request:
```json
{
  "title": "Prepare sprint demo",
  "description": "Gather slides and verify staging environment",
  "due_date": "2026-12-15",
  "priority": "high",
  "recurrence": "weekly"
}
```
Response (`201 Created`):
```json
{
  "id": 1,
  "title": "Prepare sprint demo",
  "description": "Gather slides and verify staging environment",
  "completed": false,
  "due_date": "2026-12-15",
  "priority": "high",
  "recurrence": "weekly",
  "parent": null,
  "subtasks": [],
  "created_at": "2026-11-27T15:25:00Z",
  "updated_at": "2026-11-27T15:25:00Z"
}
```

### Natural-Language Creation (`POST /api/tasks/from-text/`)
Supports `Idempotency-Key`. Handles relative dates (`"today"`, `"tomorrow"`, `"next week"`, `"in 3 days"`), recurrences (`"every day"`, `"every week"`, `"every month"`, `"every year"`), ordinal days (`"1st"`, `"15th"`), ISO dates (`YYYY-MM-DD`), and priority cues (`"urgent"`, `"low priority"`).

Request:
```json
{
  "text": "Remind me to pay rent on the 1st of every month"
}
```
Response (`201 Created`):
```json
{
  "id": 2,
  "title": "Pay rent",
  "description": "Remind me to pay rent on the 1st of every month",
  "completed": false,
  "due_date": "2026-12-01",
  "priority": "medium",
  "recurrence": "monthly",
  "parent": null,
  "subtasks": [],
  "created_at": "2026-11-27T15:26:00Z",
  "updated_at": "2026-11-27T15:26:00Z"
}
```

### Subtasks & Automated Breakdown
- `GET /api/tasks/{id}/subtasks/` — List subtasks of task `{id}` (`404` if missing)
- `POST /api/tasks/{id}/subtasks/` — Create a single subtask (`400 SUBTASK_DEPTH_EXCEEDED` if `{id}` is already a subtask)
- `POST /api/tasks/{id}/breakdown/` — Atomically generate & validate subtasks (`Idempotency-Key` supported; `400` if `{id}` is already a subtask; all-or-nothing rollback with `502` if any generated subtask fails validation)

Example `POST /api/tasks/1/breakdown/` Response (`201 Created`):
```json
{
  "parent_id": 1,
  "subtasks": [
    {
      "id": 3,
      "title": "Plan: Prepare sprint demo",
      "description": "Plan requirements and scope for: Prepare sprint demo",
      "completed": false,
      "due_date": "2026-12-15",
      "priority": "high",
      "recurrence": null,
      "parent": 1,
      "subtasks": [],
      "created_at": "2026-11-27T15:27:00Z",
      "updated_at": "2026-11-27T15:27:00Z"
    }
  ]
}
```

### Idempotency (`Idempotency-Key` Header)
Supported on `POST /api/tasks/`, `POST /api/tasks/from-text/`, and `POST /api/tasks/{id}/breakdown/`:
- Same key + same request body -> replays stored `2xx` response without creating duplicates or re-invoking `parse_task_text` / `break_down_task`.
- Same key + different request body -> `422 Unprocessable Entity` (`IDEMPOTENCY_CONFLICT`).
- Non-2xx responses are never cached, allowing clients to fix validation errors and retry with the same key.

### Filtering, Search, Ordering & Pagination
All four can be combined in a single `GET /api/tasks/` request:
```http
GET /api/tasks/?completed=false&priority=high&due_date=2026-12-10&search=invoice&ordering=-id&page=2&page_size=2
```
- Filters: `completed`, `priority`, `due_date`, `parent`
- Search (`search`): `title`, `description`
- Ordering (`ordering`): `created_at`, `due_date`, `priority`, `id` (prefix `-` for descending)
- Pagination: `page`, `page_size` (default `10`, max `100`)

### Validation Error Examples
Impossible calendar date (`due_date: "2026-02-30"`), non-boolean `completed: 2`, or whitespace-only `title: "   "` all return `400 Bad Request`:
```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Validation failed",
    "details": [
      {
        "field": "due_date",
        "issue": "must be a valid calendar date in YYYY-MM-DD format"
      }
    ]
  }
}
```

---

## AI Test Checklist Critique & Hardening

Initial AI-generated test checklists typically focus only on "happy-path" CRUD (`201`, `200`, `204`) and miss critical boundary, data-integrity, and failure-mode tests. The test suite in `tasks/tests.py` was explicitly hardened to verify every one of these gaps:

1. **Empty & whitespace-only inputs (`""`, `"   \t\n "`)**: Default DRF `CharField` validation or naive checks can accidentally accept whitespace strings or coerce non-strings (`123`, `true`). `NonEmptyStringField` rejects non-strings and whitespace-only inputs on both `POST` and `PATCH`.
2. **Unknown / non-numeric IDs (`999999`, `"abc"`)**: Default viewsets can return inconsistent DRF HTML/detail objects (`{"detail": "Not found."}`) or raise `ValueError` on non-integer PKs. Overriding `TaskViewSet` methods + `custom_exception_handler` guarantees the unified `404 NOT_FOUND` error shape everywhere, including `/subtasks/` and `/breakdown/`.
3. **Repeated `Idempotency-Key` retries**: Verified that duplicate requests return the cached `201` payload, insert only 1 PostgreSQL row, and do **not** invoke `parse_task_text` or `break_down_task` a second time.
4. **Same `Idempotency-Key` with a different payload**: Verified that reusing a key with a modified body (even after key canonicalization) returns `422 IDEMPOTENCY_CONFLICT` without mutating the database, and that failed (`400`) requests are never cached so corrected retries succeed.
5. **Impossible calendar dates (`"2026-02-30"`) & non-strict booleans (`2`, `"true"`, `null`)**: DRF's default `BooleanField` coerces `"true"`, `1`, and `0`. `StrictBooleanField` and `StrictDateField` strictly reject non-boolean values and impossible dates with `400 VALIDATION_ERROR`.
6. **Bad or failing AI parser output**: Simulated both parser exceptions and invalid parser dicts (e.g. empty `title`) to ensure `POST /api/tasks/from-text/` returns `502` with zero rows written, and verified missing `LLM_API_KEY` returns `503` instead of crashing.
7. **Subtask of a subtask & atomic breakdown rollback**: Blocked 2nd-level nesting across `POST /tasks/{id}/subtasks/`, `POST /tasks/{id}/breakdown/`, and `POST /tasks/` (`parent`), verified atomic rollback (`0` subtasks saved) when a single breakdown item fails validation, and confirmed PostgreSQL `CASCADE` deletion of subtasks when deleting a parent.

---

## Included API Artifacts
- `openapi.yaml` — Hand-crafted OpenAPI 3.0.3 specification.
- `postman_collection.json` — Complete Postman / Echo API collection covering all endpoints and edge cases.
