# Smart Pantry

A mobile-first shared household grocery inventory app. Households can track what is in stock, spot items running low, and update quantities quickly from their phones without stepping on each other's edits.

---

## Project Overview

Keeping a shared kitchen stocked is frustrating when nobody knows what is left at home: items get bought twice, essentials run out unexpectedly, and quick edits from two phones overwrite each other.

**Smart Pantry (Phase 1)** solves this with:

- **Account & JWT auth** — register, log in, and view your current profile using Argon2 password hashing and expiring JWT bearer tokens.
- **Shared households & roles** — create and switch between households. Creators are assigned `OWNER` and can add registered users by email, remove members, rename/delete the household, and transfer ownership.
- **Household grocery inventory** — add, edit, delete, search, filter by category or stock status, sort, and paginate items with decimal quantities (`pcs`, `packets`, `g`, `kg`, `ml`, `L`) and fixed categories (`Grains`, `Dairy`, `Produce`, `Spices`, `Oils`, `Snacks`, `Beverages`, `Other`).
- **Atomic quick `+/-` quantity updates** — single SQL conditional `UPDATE` prevents lost updates under concurrent edits and guarantees quantities never drop below `0`.
- **Automatic stock status** — `OUT_OF_STOCK` when `quantity == 0`, `LOW_STOCK` when `0 < quantity <= minimum_stock`, otherwise `IN_STOCK`.
- **Dashboard summary** — total, in-stock, low-stock, and out-of-stock counts, category distribution, quantity totals grouped strictly by unit, and recently updated items.

### Out of Scope (Phase 1)

Expiry tracking, shopping lists, consumption history, notifications, AI features, recipes, analytics, and barcode scanning.

### Screenshots

> _Placeholders — replace once screenshots are captured from a running instance._

| Dashboard (Mobile) | Inventory (Mobile) | Dashboard (Desktop) | Households |
| --- | --- | --- | --- |
| `docs/screenshots/dashboard-mobile.png` | `docs/screenshots/inventory-mobile.png` | `docs/screenshots/dashboard-desktop.png` | `docs/screenshots/households.png` |

---

## Technology Stack

| Layer | Technologies |
| --- | --- |
| Frontend | React 19, TypeScript 5.7, Vite 6, Tailwind CSS v4, React Router 7, Axios |
| Backend | Python 3.11, FastAPI, SQLAlchemy 2, Pydantic v2, pydantic-settings, Alembic |
| Database | PostgreSQL 16 (`psycopg` v3 driver) |
| Auth & Security | JWT (`PyJWT`), Argon2 (`argon2-cffi`), strict frontend-only CORS |
| Tooling & CI | Docker Compose, Nginx, pytest, GitHub Actions |

---

## Architecture

The browser loads the React SPA (served by Nginx in Docker Compose on port `5173`, or Vite dev server locally). All API calls go through a single Axios client (`frontend/src/lib/api.ts`) which attaches the JWT bearer token and handles `401` session expiration. FastAPI validates requests with Pydantic v2, enforces authentication and household membership on every household/inventory endpoint, and talks to PostgreSQL 16 through pooled SQLAlchemy 2 sessions.

```mermaid
flowchart LR
    User["Mobile / Desktop Browser"] --> Frontend["React SPA (Nginx :5173)"]
    Frontend -->|"REST JSON + Bearer JWT"| Backend["FastAPI API (:8000)"]
    Backend -->|"SQLAlchemy 2 Pool + Alembic"| DB[("PostgreSQL 16 (:5432)")]
```

### Data Model

- `users` — UUID PK, unique lowercase `email`, `full_name`, `password_hash`, timestamps.
- `households` — UUID PK, non-empty `name`, timestamps.
- `household_members` — UUID PK, FK `household_id` (`ON DELETE CASCADE`), FK `user_id` (`ON DELETE CASCADE`), `role` (`OWNER` | `MEMBER`), unique `(household_id, user_id)`, `created_at`.
- `inventory_items` — UUID PK, FK `household_id` (`ON DELETE CASCADE`), non-empty `name`, `category`, `quantity` (`NUMERIC(12, 3) >= 0`), `unit`, `minimum_stock` (`NUMERIC(12, 3) >= 0`), timestamps. Composite indexes on `(household_id, category)`, `(household_id, updated_at)`, and `(household_id, name)`.

---

## Project Structure

```text
smart-pantry/
├── .env.example                 # Environment variable template (never commit .env)
├── .gitignore
├── docker-compose.yml           # PostgreSQL 16 + FastAPI (auto-migrates) + Nginx SPA
├── .github/workflows/ci.yml     # Backend, PostgreSQL 16 migration, frontend & Docker CI
├── backend/
│   ├── Dockerfile
│   ├── alembic.ini
│   ├── pyproject.toml           # pytest config
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── alembic/
│   │   ├── env.py               # Reads DATABASE_URL from app settings
│   │   └── versions/
│   │       └── 0001_initial_schema.py
│   ├── app/
│   │   ├── main.py              # FastAPI app, CORS, /health, router registration
│   │   ├── core/
│   │   │   ├── config.py        # Pydantic Settings (env-based config & pool settings)
│   │   │   └── security.py      # Argon2 hashing & JWT encode/decode
│   │   ├── db/
│   │   │   ├── base.py          # DeclarativeBase naming convention & TimestampMixin
│   │   │   └── session.py       # Engine pooling, get_db(), check_database_health()
│   │   ├── models/              # User, Household, HouseholdMember, InventoryItem, enums
│   │   ├── schemas/             # Pydantic v2 request/response schemas
│   │   └── api/
│   │       ├── deps.py          # get_current_user, require_household_membership/owner
│   │       └── routes/          # auth, users, households, inventory
│   └── tests/                   # pytest suite (health, DB, auth, households, inventory)
└── frontend/
    ├── Dockerfile               # Multi-stage Node 22 build + Nginx
    ├── nginx.conf               # SPA history fallback
    ├── package.json
    ├── vite.config.ts
    └── src/
        ├── App.tsx              # Providers & React Router routes
        ├── lib/                 # Axios client + error parsing + formatters
        ├── services/            # authService, householdService, inventoryService
        ├── context/             # AuthContext, HouseholdContext, ToastContext
        ├── components/          # AppShell, ProtectedRoute, modals, badges, icons
        ├── pages/               # Login, Register, Dashboard, Inventory, Households, Settings
        └── types/api.ts         # Shared TypeScript interfaces and enum constants
```

---

## Local Setup

### Prerequisites

- Docker Desktop / Colima + Docker Compose (recommended), **or**
- Python 3.11+, Node.js 22+, and PostgreSQL 16.

### Option 1: Docker Compose (Recommended)

1. Clone the repository and enter the directory:
   ```bash
   git clone <your-repo-url>
   cd smart-pantry
   ```

2. Create a local `.env` from `.env.example` and replace placeholder secrets:
   ```bash
   cp .env.example .env
   ```
   Generate a strong `SECRET_KEY`:
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

3. Build and start everything (PostgreSQL 16, automatic Alembic migrations, FastAPI backend, and Nginx-served frontend):
   ```bash
   docker compose up --build
   ```

4. Access the services:
   - Frontend: `http://localhost:5173`
   - Backend API: `http://localhost:8000`
   - Interactive OpenAPI docs: `http://localhost:8000/docs`
   - Health check: `http://localhost:8000/health`

### Option 2: Run Locally Without Docker

#### Backend

```bash
cd backend
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

export DATABASE_URL="postgresql+psycopg://smart_pantry:<password>@localhost:5432/smart_pantry"
export SECRET_KEY="replace-with-a-long-random-secret-key"

# Apply migrations
alembic upgrade head

# Start dev server with reload
uvicorn app.main:app --reload --port 8000
```

#### Frontend

```bash
cd frontend
npm ci
VITE_API_BASE_URL=http://localhost:8000 npm run dev
```

### Useful Development Commands

```bash
# Backend tests
cd backend && .venv/bin/pytest -v

# Backend syntax check
cd backend && .venv/bin/python -m compileall -q app tests alembic

# Database migrations
cd backend && .venv/bin/alembic upgrade head
cd backend && .venv/bin/alembic check
cd backend && .venv/bin/alembic downgrade base
cd backend && .venv/bin/alembic revision --autogenerate -m "describe change"

# Frontend type-check & production build
cd frontend && npx tsc -p tsconfig.app.json --noEmit
cd frontend && npm run build

# Docker Compose validation & logs
docker compose config -q
docker compose logs -f backend
```

---

## API Documentation

Protected endpoints require `Authorization: Bearer <access_token>`.

### Health

- **`GET /health`** — checks application and database connectivity.
  - `200 OK`: `{"status": "ok", "database": "ok"}`
  - `503 Service Unavailable`: `{"status": "degraded", "database": "unavailable"}`

### Authentication & Users

- **`POST /auth/register`** (`201 Created` | `409 Conflict` duplicate email | `422` invalid input)
  ```json
  // Request
  { "email": "alice@example.com", "full_name": "Alice", "password": "strong-password-123" }

  // Response (password_hash is never returned)
  {
    "id": "uuid",
    "email": "alice@example.com",
    "full_name": "Alice",
    "created_at": "2026-12-29T08:00:00Z",
    "updated_at": "2026-12-29T08:00:00Z"
  }
  ```
- **`POST /auth/login`** (`200 OK` | `401 Unauthorized`)
  ```json
  // Request
  { "email": "alice@example.com", "password": "strong-password-123" }

  // Response
  { "access_token": "<jwt>", "token_type": "bearer", "expires_in": 3600 }
  ```
- **`GET /auth/me`** and **`GET /api/v1/users/me`** (`200 OK` | `401 Unauthorized`) — returns the current authenticated user profile.

### Households & Member Management

Mounted at both `/api/v1/households` and `/households`.

| Method | Path | Access | Description |
| --- | --- | --- | --- |
| `POST` | `/` | Authenticated | Create household; creator becomes `OWNER` (`201`) |
| `GET` | `/` | Authenticated | List caller's households (`200`) |
| `GET` | `/{household_id}` | Member | Get household details (`200` / `403`) |
| `PATCH` | `/{household_id}` | `OWNER` | Rename household (`200` / `403` / `422`) |
| `DELETE` | `/{household_id}` | `OWNER` | Delete household and cascade members/items (`204`) |
| `POST` | `/{household_id}/members` | `OWNER` | Add registered user by `{ "email": "..." }` as `MEMBER` (`201` / `404` / `409`) |
| `GET` | `/{household_id}/members` | Member | List household members (`200` / `403`) |
| `DELETE` | `/{household_id}/members/{user_id}` | `OWNER` | Remove member (`204` / `404` / `409` self or last owner) |
| `PATCH` | `/{household_id}/members/{user_id}/role` | `OWNER` | Update role (`200` / `404` / `409` self, granting `OWNER`, or demoting last owner) |
| `POST` | `/{household_id}/transfer-ownership` | `OWNER` | Atomically transfer ownership to `{ "user_id": "<uuid>" }` (`200` / `404` / `409`) |

### Inventory

All routes are scoped under `/api/v1/households/{household_id}/inventory`. Both `OWNER` and `MEMBER` roles can manage inventory. Accessing another household's `household_id` returns `403`; referencing another household's `item_id` returns `404`.

- **`POST /`** (`201 Created`)
  ```json
  // Request
  {
    "name": "Basmati Rice",
    "category": "Grains",
    "quantity": "2.5",
    "unit": "kg",
    "minimum_stock": "1"
  }

  // Response
  {
    "id": "uuid",
    "household_id": "uuid",
    "name": "Basmati Rice",
    "category": "Grains",
    "quantity": "2.500",
    "unit": "kg",
    "minimum_stock": "1.000",
    "stock_status": "IN_STOCK",
    "created_at": "2026-12-29T08:00:00Z",
    "updated_at": "2026-12-29T08:00:00Z"
  }
  ```
- **`GET /`** (`200 OK`) — query params: `search`, `category`, `low_stock` (`true` | `false`), `sort_by` (`name` | `quantity` | `created_at` | `updated_at`), `sort_order` (`asc` | `desc`), `page` (`>= 1`), `page_size` (`1..100`).
- **`GET /summary`** (`200 OK`) — returns `total_items`, `in_stock_count`, `low_stock_count`, `out_of_stock_count`, `category_counts`, `quantity_by_unit`, and `recently_updated` (latest 5 items).
- **`GET /{item_id}`** (`200 OK` | `404 Not Found`)
- **`PATCH /{item_id}`** (`200 OK` | `404 Not Found` | `422`) — partial update; rejects explicit `null` values for required fields.
- **`PATCH /{item_id}/quantity`** (`200 OK` | `404` | `409 Conflict` if result `< 0`)
  ```json
  { "delta": "-1" }
  ```
- **`DELETE /{item_id}`** (`204 No Content` | `404 Not Found`)

---

## Environment Variables

All configuration comes from environment variables (see `.env.example`). Never commit `.env` or real secrets.

| Variable | Example / Purpose |
| --- | --- |
| `POSTGRES_USER` | PostgreSQL username used by the `db` container |
| `POSTGRES_PASSWORD` | PostgreSQL password used by the `db` container |
| `POSTGRES_DB` | PostgreSQL database name |
| `POSTGRES_PORT` | Host port mapped to PostgreSQL `5432` (default `5432`) |
| `DATABASE_URL` | SQLAlchemy URL (`postgresql+psycopg://user:pass@host:5432/db`) |
| `DB_POOL_SIZE` | SQLAlchemy connection pool size (default `5`) |
| `DB_MAX_OVERFLOW` | Extra overflow connections above pool size (default `10`) |
| `DB_POOL_TIMEOUT` | Seconds to wait for a pooled connection (default `30`) |
| `DB_POOL_RECYCLE` | Seconds before recycling idle connections (default `1800`) |
| `SECRET_KEY` | Signing secret for JWT access tokens (must be non-empty in runtime) |
| `JWT_ALGORITHM` | JWT signing algorithm (default `HS256`) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | JWT access token lifetime in minutes (default `60`) |
| `CORS_ORIGINS` | Comma-separated allowed frontend origins (default `http://localhost:5173`) |
| `BACKEND_PORT` | Host port mapped to FastAPI `8000` (default `8000`) |
| `VITE_API_BASE_URL` | Backend base URL baked into the frontend build (default `http://localhost:8000`) |
| `FRONTEND_PORT` | Host port mapped to Nginx `80` (default `5173`) |

---

## Troubleshooting

- **Docker daemon unavailable**: Start Docker Desktop or Colima (`colima start`) before running `docker compose up --build`.
- **`GET /health` returns `503`**: PostgreSQL is unreachable or credentials in `DATABASE_URL` do not match `POSTGRES_*`. Verify `docker compose ps` and `docker compose logs db`.
- **Tables missing after startup**: Confirm the backend migration command succeeded via `docker compose logs backend`, or run `docker compose exec backend alembic upgrade head`.
- **`RuntimeError: SECRET_KEY environment variable must be configured`**: Set a non-empty `SECRET_KEY` in `.env` or your shell environment before calling auth endpoints.
- **CORS errors in the browser**: Ensure `CORS_ORIGINS` matches the exact scheme, host, and port of the frontend (e.g. `http://localhost:5173`, with no trailing slash).
- **Frontend calls the wrong API URL in Docker**: `VITE_API_BASE_URL` is a Vite build-time argument; rebuild the frontend image after changing it (`docker compose up --build frontend`).
- **Port already in use (`5432`, `8000`, `5173`)**: Stop the conflicting local service or override `POSTGRES_PORT`, `BACKEND_PORT`, or `FRONTEND_PORT` in `.env`.
