# Task Manager REST API

A Django + Django REST Framework (DRF) backend backed by PostgreSQL in Docker for task management, natural-language task creation, single-level subtasks and automated task breakdowns, idempotent retries, and indexed filtering, search, ordering, and pagination.

---

## Architecture & Design Highlights

- **PostgreSQL 17 in Docker (`docker-compose.yml`)**: Runs with persistent storage, healthchecks (`pg_isready`), and environment-driven database configuration in `config/settings.py`.
- **Indexed Queries & N+1 Prevention (`tasks/models.py`, `tasks/views.py`)**:
  - B-tree indexes on `priority`, `completed`, `due_date`, `created_at`, and `parent` enable `O(log N)` filtering and ordering.
  - `TaskViewSet` loads querysets with `select_related("parent").prefetch_related("subtasks")` to keep query counts bounded when listing tasks with nested subtasks.
- **Unified Error Contract (`tasks/errors.py`)**: Every error response (`400`, `404`, `405`, `422`, `502`, `503`) uses one JSON schema:
  ```json
  {
    "error": {
      "code": "VALIDATION_ERROR",
      "message": "Validation failed",
      "details": [{ "field": "title", "issue": "must not be empty" }]
    }
  }
  ```
- **Swappable Natural-Language Parser (`tasks/ai.py`)**: Rule-based `datetime` and regex parsing in v1 behind a clean function contract; all generated payloads pass through `TaskSerializer` before persistence.
- **Thread-Safe Idempotency (`tasks/idempotency.py`)**: Uses a `threading.Lock`-guarded module-level dictionary with `O(1)` key lookups and SHA-256 canonical JSON payload digests. Caches only `2xx` responses and returns `422 IDEMPOTENCY_CONFLICT` on payload mismatches.

---

## How to Run the Project

### Prerequisites
- Python 3.12+
- Docker Desktop running (`docker info`)

### 1. Navigate to the Project Directory
```bash
cd "Task Manager"
```

### 2. Create and Activate a Virtual Environment
```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
```
```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

### 4. Configure Environment Variables (Optional)
Default values in `config/settings.py` already match `docker-compose.yml` (`DB_NAME=tasks_db`, `DB_USER=taskuser`, `DB_PASSWORD=taskpass`, `DB_HOST=127.0.0.1`, `DB_PORT=5432`). To customize locally, copy `.env.example` to `.env`:
```bash
# macOS / Linux
cp .env.example .env
```
```powershell
# Windows PowerShell
Copy-Item .env.example .env
```

To configure optional LLM mode via `LLM_API_KEY`:
```bash
# macOS / Linux
export USE_LLM=True
export LLM_API_KEY="your-api-key-here"
```
```powershell
# Windows PowerShell
$env:USE_LLM = "True"
$env:LLM_API_KEY = "your-api-key-here"
```
If LLM mode is enabled (`USE_LLM=True` or `{"use_llm": true}` in the request) and `LLM_API_KEY` is missing or empty, `POST /api/tasks/from-text/` returns `503 LLM_UNAVAILABLE` in the unified error schema.

### 5. Start Docker PostgreSQL & Run Migrations
```bash
docker compose up -d --wait
docker compose ps
python manage.py makemigrations
python manage.py migrate
```

### 6. Start the Development Server
```bash
python manage.py runserver
```
The API is served at `http://127.0.0.1:8000/api/tasks/`.

### 7. Run Automated Tests
Tests execute against a temporary test database (`test_tasks_db`) on the running Docker PostgreSQL instance:
```bash
python manage.py test -v 2
```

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
```

- **Parameters**:
  - `text`: Non-empty natural-language instruction (e.g., `"Remind me to pay rent on the 1st of every month"`).
  - `today`: Optional reference `datetime.date` (defaults to `timezone.localdate()`), allowing deterministic unit testing.
  - `use_llm`: Optional keyword-only flag to trigger LLM mode per call (otherwise reads `settings.USE_LLM`).
- **Return Contract**:
  ```python
  {
      "title": str,               # Concise non-empty title (<= 255 chars)
      "description": str,         # Non-empty description
      "due_date": str | None,     # "YYYY-MM-DD" string or None
      "recurrence": str | None,   # "daily", "weekly", "monthly", "yearly", or None
      "priority": str,            # "low", "medium", or "high"
  }
  ```
- **Rule-Based Behavior (v1)**:
  - Relative dates: `"today"`, `"tomorrow"`, `"next week"`, `"in N days"`.
  - Explicit ISO dates: `"YYYY-MM-DD"`.
  - Ordinal days of month: `"1st"`, `"15th"`, `"31st"`, resolving to the next valid calendar occurrence on or after `today`.
  - Recurrence cadences: `"every day"`/`"daily"`, `"every week"`/`"weekly"`, `"every month"`/`"monthly"`, `"every year"`/`"yearly"`.
  - Priority cues: `"urgent"`, `"asap"`, `"critical"`, `"high priority"` -> `"high"`; `"low priority"`, `"someday"` -> `"low"`.
- **Replacing with an LLM**: Implement `_parse_with_llm(text, base_date, api_key)` in `tasks/ai.py` returning the dictionary above. The view validates all parser output with `TaskSerializer`, returning `502` with zero database writes if parsing raises an error or produces invalid fields, and `503` if LLM mode is active without `LLM_API_KEY`.

---

## Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/tasks/` | List tasks with filtering, search, ordering, and pagination |
| `POST` | `/api/tasks/` | Create a task (supports `Idempotency-Key`) |
| `GET` | `/api/tasks/{id}/` | Retrieve a single task and its subtasks |
| `PUT` | `/api/tasks/{id}/` | Full update of a task |
| `PATCH` | `/api/tasks/{id}/` | Partial update of a task |
| `DELETE` | `/api/tasks/{id}/` | Delete a task (cascade-deletes all subtasks) |
| `POST` | `/api/tasks/from-text/` | Create a task from natural-language text (supports `Idempotency-Key`) |
| `GET` | `/api/tasks/{id}/subtasks/` | List subtasks of task `{id}` |
| `POST` | `/api/tasks/{id}/subtasks/` | Create a subtask under task `{id}` (max depth: 1) |
| `POST` | `/api/tasks/{id}/breakdown/` | Atomically break task `{id}` into subtasks (supports `Idempotency-Key`) |

---

## Sample Requests & Responses

### 1. Create Task (`POST /api/tasks/`)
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

### 2. List Tasks with Filtering, Search, Ordering & Pagination (`GET /api/tasks/`)
```http
GET /api/tasks/?completed=false&priority=high&due_date=2026-12-15&search=sprint&ordering=-created_at&page=1&page_size=5
```
Supported query parameters:
- Filters: `completed`, `priority`, `due_date`, `parent`
- Search (`search`): substring match on `title` and `description`
- Ordering (`ordering`): `created_at`, `due_date`, `priority`, `id` (prefix `-` for descending)
- Pagination: `page`, `page_size` (default `10`, max `100`)

Response (`200 OK`):
```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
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
  ]
}
```

### 3. Partial Update & Delete (`PATCH` / `DELETE /api/tasks/{id}/`)
`PATCH /api/tasks/1/` request:
```json
{
  "completed": true
}
```
`DELETE /api/tasks/1/` returns `204 No Content` and cascade-deletes all subtasks in PostgreSQL.

### 4. Natural-Language Task Creation (`POST /api/tasks/from-text/`)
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
Error cases:
- Invalid/empty `text`: `400 VALIDATION_ERROR`
- Parser exception or invalid parser output (zero rows saved): `502 AI_PARSER_ERROR` / `502 AI_OUTPUT_INVALID`
- LLM mode enabled without `LLM_API_KEY`: `503 LLM_UNAVAILABLE`

### 5. Subtasks & Task Breakdown
`POST /api/tasks/1/subtasks/` request:
```json
{
  "title": "Draft architecture slides",
  "description": "Summarize system metrics for Q4",
  "priority": "high"
}
```
Response (`201 Created`):
```json
{
  "id": 3,
  "title": "Draft architecture slides",
  "description": "Summarize system metrics for Q4",
  "completed": false,
  "due_date": null,
  "priority": "high",
  "recurrence": null,
  "parent": 1,
  "subtasks": [],
  "created_at": "2026-11-27T15:27:00Z",
  "updated_at": "2026-11-27T15:27:00Z"
}
```
`POST /api/tasks/1/breakdown/` (splits conjunctions/commas or creates Plan/Execute/Review phases atomically):
```json
{
  "parent_id": 1,
  "subtasks": [
    {
      "id": 4,
      "title": "Plan: Prepare sprint demo",
      "description": "Plan requirements and scope for: Prepare sprint demo",
      "completed": false,
      "due_date": "2026-12-15",
      "priority": "high",
      "recurrence": null,
      "parent": 1,
      "subtasks": [],
      "created_at": "2026-11-27T15:28:00Z",
      "updated_at": "2026-11-27T15:28:00Z"
    }
  ]
}
```
Attempting `POST /api/tasks/{subtask_id}/subtasks/` or `POST /api/tasks/{subtask_id}/breakdown/` returns `400 SUBTASK_DEPTH_EXCEEDED`.

### 6. Idempotent Retries (`Idempotency-Key`)
Send `Idempotency-Key: order-sync-001` on `POST /api/tasks/`, `POST /api/tasks/from-text/`, or `POST /api/tasks/{id}/breakdown/`:
- Same key + same body -> returns the stored `201` response immediately without creating duplicate rows or re-running `parse_task_text` / `break_down_task`.
- Same key + different body -> `422 Unprocessable Entity`:
  ```json
  {
    "error": {
      "code": "IDEMPOTENCY_CONFLICT",
      "message": "Idempotency-Key was already used with a different request payload",
      "details": [
        {
          "field": "Idempotency-Key",
          "issue": "cannot reuse key with a different request body"
        }
      ]
    }
  }
  ```
- Failed (`4xx`/`5xx`) requests are never cached so clients can fix errors and retry with the same key.

### 7. Validation & Not-Found Error Examples
Impossible date (`due_date: "2026-02-30"`), non-boolean `completed: 2`, or whitespace `title: "   "` returns `400 Bad Request`:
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
Unknown or out-of-range task ID (`GET /api/tasks/999999/`) returns `404 Not Found`:
```json
{
  "error": {
    "code": "NOT_FOUND",
    "message": "Task not found",
    "details": [
      {
        "field": "id",
        "issue": "Task with id '999999' was not found"
      }
    ]
  }
}
```

---

## AI Test Checklist Critique & Hardening

Standard AI-generated test checklists tend to cover only happy-path CRUD (`201`, `200`, `204`) and miss boundary, concurrency, and schema-integrity cases. The suite in `tasks/tests.py` addresses these specific blind spots:

| Gap Missed by Basic Checklists | How It Was Hardened & Tested |
|---|---|
| **Empty & whitespace inputs** | `NonEmptyStringField` rejects `""`, `"   \t\n "`, and non-strings on both `POST` and `PATCH` with `400 VALIDATION_ERROR`. |
| **Unknown, non-numeric, and overflow IDs** | `TaskViewSet` overrides and `custom_exception_handler` catch `DoesNotExist`, `ValueError`, and PostgreSQL `bigint` `DataError`, returning `404 NOT_FOUND` across CRUD, `/subtasks/`, and `/breakdown/`. |
| **Repeated `Idempotency-Key` retries** | Verified that identical retries replay the cached `201` response, create only 1 PostgreSQL row, and do not re-invoke `parse_task_text` or `break_down_task`. |
| **Same `Idempotency-Key` with different body** | Verified `422 IDEMPOTENCY_CONFLICT` on payload mismatch (after canonical JSON hashing), and verified failed `400` responses are not cached so corrected retries succeed. |
| **Impossible dates & coerced booleans** | `StrictDateField` rejects `"2026-02-30"` and `"2026-02-29"` while accepting valid leap dates (`"2024-02-29"`); `StrictBooleanField` rejects `"abc"`, `2`, `1`, `0`, `"true"`, and `null`. |
| **Bad or failing parser output** | Mocked parser exceptions and invalid parser dicts (e.g. blank `title`) to confirm `502` with zero rows saved; verified missing `LLM_API_KEY` in LLM mode returns `503` instead of crashing. |
| **Subtask of a subtask & partial breakdown failure** | Blocked 2nd-level nesting across `/subtasks/`, `/breakdown/`, and `POST`/`PATCH /tasks/`; verified atomic rollback (0 subtasks saved) if one breakdown item fails validation; verified PostgreSQL `CASCADE` deletion of subtasks on parent delete. |

---

## API Specifications & Collections
- `openapi.yaml`: OpenAPI 3.0.3 specification covering all paths, headers, query parameters, schemas, and error responses.
- `postman_collection.json`: Postman v2.1 / Echo API collection covering all endpoints, idempotency flows, filtering/pagination, and error edge cases.
