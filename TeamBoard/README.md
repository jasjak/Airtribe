# TeamBoard — B2B Knowledge Base API

TeamBoard is a multi-tenant B2B Knowledge Base backend built with **Django 5**, **Django REST Framework**, **SimpleJWT**, and **PostgreSQL**. Customers register to receive a server-generated API key (`secrets.token_urlsafe(32)`) and JWT access token, query curated technical Q&A entries (with every query logged atomically for usage-based billing), and platform admins inspect live usage analytics.

---

## Quick Start (Docker PostgreSQL + Local Django)

### 1. Start PostgreSQL
```bash
docker compose up -d
```
To also launch **pgAdmin** on `http://localhost:5050`:
```bash
docker compose --profile tools up -d
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` and set a strong `SECRET_KEY`:
```bash
cp .env.example .env
```
> **Note:** `teamboard/settings.py` loads `.env` via `python-dotenv` and fails loudly at startup (`ImproperlyConfigured`) if `SECRET_KEY`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, or `DB_PORT` is missing or blank. Never commit `.env`.

### 3. Create Virtual Environment & Install Dependencies
```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

### 4. Run Migrations & Seed the Knowledge Base
```bash
python manage.py migrate
python manage.py seed_kb
```
`seed_kb` is idempotent (`get_or_create`) and seeds 14 `KBEntry` records across all 5 categories (`api`, `database`, `cloud`, `framework`, `general`).

### 5. Run the Development Server & Tests
```bash
python manage.py runserver
```
Run the automated test suite:
```bash
python manage.py test -v 2
```

---

## API Endpoints & RBAC Design

| Endpoint | Method | Auth / Permission | Purpose |
| :--- | :--- | :--- | :--- |
| `/api/auth/register/` | `POST` | Public (`authentication_classes = []`, `permission_classes = []`) | Creates `User` inside `transaction.atomic()`, auto-creates `Company` + `api_key` via `post_save` signal, ignores any `role`/`is_staff` escalation, returns `201` with `api_key` & JWT `access`. |
| `/api/auth/login/` | `POST` | Public (`authentication_classes = []`, `permission_classes = []`) | Authenticates via `authenticate()`, guards missing `Company`, returns `200` with JWT `access`, `company_name`, and `api_key`. |
| `/api/auth/rotate-api-key/` | `POST` | JWT or `X-API-Key` (`IsAuthenticated`) | Atomically generates and persists a new `api_key` for `request.user.company`. |
| `/api/kb/query/` | `POST` | JWT or `X-API-Key` (`IsAuthenticated`) | Derives `company` strictly from `request.user.company`, searches `KBEntry` via `Q(question__icontains=...) \| Q(answer__icontains=...)` (with optional `?limit=&offset=` pagination), and logs `QueryLog` inside `transaction.atomic()` even when `count == 0`. |
| `/api/admin/usage-summary/` | `GET` | JWT or `X-API-Key` + `IsAdminUser` | Checks `request.user.company.role == Company.Role.ADMIN` (never `is_staff` or `is_superuser`). Returns `total_queries`, `active_companies`, and top 5 `top_search_terms`. |

---

## Rate Limiting, API Key Auth & Idempotency Cleanup

- **Dual Authentication:** Requests can authenticate with `Authorization: Bearer <jwt>` or `X-API-Key: <api_key>`, and keys can be rotated via `POST /api/auth/rotate-api-key/`.
- **Rate Limiting:** DRF `AnonRateThrottle` (`60/min`) and `UserRateThrottle` (`120/min`) protect all endpoints against abuse.
- **Idempotency TTL Cleanup:** Run `python manage.py cleanup_idempotency --hours 24` to purge expired `IdempotencyRecord` rows.

---

## PostgreSQL-Backed Idempotency

`POST /api/auth/register/` and `POST /api/kb/query/` support an optional `Idempotency-Key` header (up to 128 characters):
- Backed by `IdempotencyRecord` in PostgreSQL with a `UniqueConstraint` on `(scope, endpoint, idempotency_key)` and a SHA-256 hash of the canonicalized JSON body.
- Replays with the same key and payload return the persisted response without duplicating `User` or `QueryLog` rows.
- Reusing a key with a different payload returns `409 Conflict`.
- Concurrent requests racing on the same key are resolved atomically via `transaction.atomic()` + `IntegrityError` handling so losing transactions roll back cleanly.

---

## Complexity & Database Index Notes

| Endpoint | Time Complexity | Space Complexity | Notes & Index Trade-offs |
| :--- | :--- | :--- | :--- |
| `POST /api/auth/register/` | $O(1)$ | $O(1)$ | Unique index lookups on `auth_user.username` and `kb_company.api_key`. |
| `POST /api/auth/login/` | $O(1)$ | $O(1)$ | Indexed `username` lookup + PBKDF2 hash verification + `OneToOne` `company` lookup. |
| `POST /api/kb/query/` | $O(N + K)$ | $O(K)$ | $N$ = `KBEntry` rows, $K$ = matched rows. Backed by PostgreSQL `pg_trgm` GIN indexes (`kbentry_question_trgm_idx`, `kbentry_answer_trgm_idx`) to accelerate `icontains` queries, and materializes `list(queryset)` once inside `transaction.atomic()` so `len(entries)` avoids a separate `SELECT COUNT(*)`. |
| `GET /api/admin/usage-summary/` | $O(M \log M)$ | $O(M)$ | $M$ = `QueryLog` rows; supported by B-tree `Meta.indexes` on `search_term`, `queried_at`, and `(company, queried_at)` for fast grouping, distinct company counts, and time-windowed analytics. |

---

## Postman Collection & PGAdmin Verification (Scenario 11)

Import `postman/TeamBoard.postman_collection.json` into Postman. Collection variables (`base_url`, `access_token`, `admin_token`, `api_key`) are preconfigured and automatically populated by test scripts.

To promote a registered company to `ADMIN` for Scenarios 10 and 11:
```bash
python manage.py shell -c "from kb.models import Company; c = Company.objects.get(user__username='acmecorp'); c.role = Company.Role.ADMIN; c.save(update_fields=['role'])"
```

After running Scenarios 6 (hit) and 7 (zero-result query), verify `QueryLog` rows in **pgAdmin** (`http://localhost:5050`) or `psql`:
```sql
SELECT ql.id,
       c.company_name,
       ql.search_term,
       ql.results_count,
       ql.queried_at
FROM kb_querylog ql
JOIN kb_company c ON c.id = ql.company_id
ORDER BY ql.queried_at DESC;
```

---

## Areas for Further Improvement

- **Ranked Full-Text Search:** Add PostgreSQL `SearchVectorField` + `SearchRank` relevance scoring alongside trigram matching.
- **Per-Tenant Tiered Quotas:** Enforce monthly query quotas and plan-based throttling per `Company` billing tier.
- **Audit Webhooks:** Emit signed webhook events when usage thresholds or API key rotations occur.
