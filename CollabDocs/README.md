# CollabDocs API

A collaborative document, workspace, versioning, and threaded commenting backend built with **Python**, **Django**, **Django REST Framework (DRF)**, and **PostgreSQL 16 (Docker)**.

---

## Architecture & Project Layout

```text
CollabDocs/
├── config/                  # Django project settings, root URL routing, WSGI/ASGI
├── core/                    # RequestLoggingMiddleware, IdempotencyMiddleware, IdempotencyRecord, unified error handling
├── users/                   # User model (UUID PK, CharField email, unique phone) & UserViewSet
├── workspaces/              # Workspace & WorkspaceMember models, atomic owner-admin creation, summary stats
├── documents/               # Document & DocumentVersion models, select_for_update versioning, post_save signals
├── comments/                # Self-referential threaded Comment model & O(1)-query serializer
├── tags/                    # Tag model (M2M to Document) & TagViewSet
├── audit/                   # AuditLog model & actor/date-range filtered AuditLogViewSet
├── docker-compose.yml       # PostgreSQL 16-alpine with named volume collabdocs_pgdata & pg_isready healthcheck
├── .env.example             # Environment variable template (never commit .env)
├── requirements.txt         # Exact pinned Python dependencies
├── postman_collection.json  # Postman Collection v2.1 covering all 17 endpoints across 6 folders
└── manage.py
```

---

## Setup Instructions

### 1. Clone & Navigate
```bash
git clone https://github.com/jasjak/Airtribe.git
cd Airtribe/CollabDocs
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` and set a cryptographically random `DJANGO_SECRET_KEY`:
```bash
cp .env.example .env
```
Example `.env`:
```dotenv
DJANGO_SECRET_KEY=<your-cryptographically-random-secret-key>
DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1

DB_ENGINE=django.db.backends.postgresql
DB_NAME=collabdocs_db
DB_USER=collabdocs_user
DB_PASSWORD=collabdocs_pass
DB_HOST=127.0.0.1
DB_PORT=5432
```

### 3. Start PostgreSQL in Docker
```bash
docker compose up -d
```
Verify the database container is healthy:
```bash
docker compose ps
```

### 4. Create Virtual Environment & Install Dependencies
**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 5. Apply Database Migrations
```bash
python manage.py makemigrations
python manage.py migrate
```

### 6. Run the Development Server
```bash
python manage.py runserver
```
The API will be available at `http://127.0.0.1:8000/api/`.

### 7. Run the Automated Test Suite
```bash
python manage.py test -v 2
```
The test suite runs against PostgreSQL and verifies all 17 endpoints, atomic rollbacks, `post_save` `AuditLog` signals, `409 Conflict` duplicate constraints, `Q` filtering, aggregations, $O(1)$ query behavior on threaded comments, multi-threaded concurrency for `Idempotency-Key` and `DocumentVersion` row locking, and end-to-end execution of `postman_collection.json` against a live server.

---

## API Endpoint Reference (17 Endpoints)

| # | Resource | Method | Endpoint | Description |
|---|----------|--------|----------|-------------|
| 1 | Users | `POST` | `/api/users/` | Create a new user (`UUID` PK, unique `email` & `phone`) |
| 2 | Users | `GET` | `/api/users/{id}/` | Retrieve a user by UUID |
| 3 | Workspaces | `POST` | `/api/workspaces/` | Create workspace and atomically add `owner` as `admin` member |
| 4 | Workspaces | `GET` | `/api/workspaces/{id}/` | Retrieve workspace with annotated `member_count` |
| 5 | Workspaces | `POST` | `/api/workspaces/{id}/members/` | Add a workspace member with role (`admin`, `editor`, `viewer`) |
| 6 | Workspaces | `GET` | `/api/workspaces/{id}/members/` | List all workspace members with nested user details |
| 7 | Workspaces | `GET` | `/api/workspaces/{id}/summary/` | Workspace `document_count`, `member_count`, and `total_comments` |
| 8 | Documents | `POST` | `/api/documents/` | Create document + `v1` `DocumentVersion` + `AuditLog` atomically |
| 9 | Documents | `PUT` | `/api/documents/{id}/` | Update document and atomically append next `DocumentVersion` |
| 10 | Documents | `GET` | `/api/documents/` | List/filter by `workspace`, `status`, `tag`, `title`, and `search` (`Q` OR) |
| 11 | Documents | `GET` | `/api/documents/{id}/versions/` | List all versions of a document ordered by `version_number` |
| 12 | Documents | `GET` | `/api/documents/{id}/stats/` | Document `version_count`, `comment_count`, and `contributor_count` |
| 13 | Documents | `POST` | `/api/documents/{id}/tags/` | Attach one or more tags (by UUID or name) idempotently |
| 14 | Comments | `POST` | `/api/comments/` | Add a top-level comment or reply (same-document parent validated) |
| 15 | Comments | `GET` | `/api/comments/?document={id}` | List threaded comments for a document with nested `replies` |
| 16 | Tags | `POST` | `/api/tags/` | Create a tag (`409 Conflict` on duplicate name) |
| 17 | Audit Logs | `GET` | `/api/audit-logs/` | List audit logs filtered by `actor`, `start_date`, and `end_date` |

---

## Concurrency, Atomicity & Idempotency Notes

### PostgreSQL-Backed Idempotency (`IdempotencyRecord`)
Mutating requests (`POST`, `PUT`, `PATCH`) carrying an `Idempotency-Key` header are intercepted by `core.middleware.IdempotencyMiddleware` and backed by `core.models.IdempotencyRecord` (with `UniqueConstraint(fields=["idempotency_key", "method", "path"])`):
1. **Key Validation**: Empty keys or keys > 255 characters return `400 Bad Request`.
2. **Canonical Payload Hash**: Computes SHA-256 over `(method, normalized_path, canonical_json_body)`.
3. **Atomic Claim & Row Locking**: Claims `(idempotency_key, method, path)` inside `transaction.atomic()` using `select_for_update().get_or_create(...)` and catches `IntegrityError` races cleanly.
4. **Replay & Conflict Semantics**:
   - Identical completed request -> replays stored `status_code` and `response_body` with `X-Idempotent-Replayed: true`.
   - Same key with different payload, HTTP method, or path -> returns `409 Conflict`.
   - Identical request still in-flight (`is_completed=False`) -> returns `409 Conflict` instructing retry.
   - Unhandled exceptions or `5xx` responses -> delete the incomplete `is_completed=False` lock so subsequent retries are never blocked.

### Row-Locked Sequential Document Versioning
Every `Document` save runs inside `transaction.atomic()`. Updates lock the parent `Document` row via `select_for_update()` before incrementing `DocumentVersion.objects.filter(document=locked_doc).count() + 1`, preventing duplicate `version_number` collisions under concurrent writes. A `pre_save`/`post_save` signal pair in `documents/signals.py` writes the corresponding `AuditLog` (`created` or `updated`) inside the same atomic transaction.

### Query Optimization
- `select_related()` on foreign keys (`owner`, `workspace`, `created_by`, `author`, `saved_by`, `actor`) prevents N+1 lookups.
- `prefetch_related()` + an in-memory parent-to-children map in `CommentViewSet.list()` serializes arbitrarily nested comment threads in constant SQL queries.
- Database indexes are declared on `Document.status`, `Document.updated_at`, `AuditLog.action`, `AuditLog.timestamp`, `Comment.created_at`, and `IdempotencyRecord`.

---

## Postman Collection

Import [`postman_collection.json`](./postman_collection.json) into Postman.
- Default collection variable: `base_url = http://127.0.0.1:8000`
- Test scripts automatically capture `user_id`, `member_user_id`, `workspace_id`, `document_id`, `comment_id`, and `tag_id` as you run requests sequentially across the 6 folders (`Users`, `Workspaces`, `Documents`, `Comments`, `Tags`, `Audit Logs`).

---

## Demo Video

- **Google Drive Demo Folder:** https://drive.google.com/drive/folders/1DIEPgTFzpEzsKWrnvWkl0K0AFpVK0Uo_?usp=sharing
