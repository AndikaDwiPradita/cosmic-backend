# Cosmic Backend

Personal Backend-as-a-Service project for the owner's own applications.

## Phase 1
Responsive monochrome dashboard and FastAPI health endpoint.

## Phase 2 — PostgreSQL and project persistence (complete)
- PostgreSQL connection through SQLAlchemy + psycopg.
- Alembic migration creates the `projects` table.
- Protected project API: list, create, update and delete.
- Admin token is required in the `X-Cosmic-Admin-Token` request header.
- Dashboard reads and writes projects through the API; the database is the source of truth.
- Project data is no longer saved in browser localStorage.

## Backend environment variables
- `DATABASE_URL`: private PostgreSQL connection URL.
- `COSMIC_ADMIN_TOKEN`: long random secret used by the personal dashboard.
- `FRONTEND_ORIGINS`: comma-separated exact frontend origins, no wildcard in production.

## Local backend
```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill DATABASE_URL, COSMIC_ADMIN_TOKEN and FRONTEND_ORIGINS in .env
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
Health: `/health`; API docs: `/docs`.

## Local frontend
```bash
cd frontend
python -m http.server 5500
```
Open `http://127.0.0.1:5500`. Set the backend URL and admin token in Settings.

## Project API
- `GET /api/projects`
- `POST /api/projects`
- `PUT /api/projects/{project_id}`
- `DELETE /api/projects/{project_id}`

All project endpoints require `X-Cosmic-Admin-Token`.

## Deployment
- Vercel Root Directory: `frontend`.
- Railway API Root Directory: `/backend`.
- Railway runs `alembic upgrade head` before starting the API.
- Keep database connections on Railway's private network. Never put `DATABASE_URL` or the admin token in frontend source code.

## Phase 3 — Project database workspace

The SQL editor includes a lightweight in-browser syntax highlighter. Integration checks also verify primary-key metadata and row editing against PostgreSQL.
- Every project receives a deterministic PostgreSQL schema named `project_<project UUID without hyphens>`.
- Existing projects are backfilled with schemas at API startup; existing `public` data is not reset.
- Project rename keeps its schema; project deletion drops only its own schema with CASCADE.
- Table API: list/create/drop tables, add/alter/drop columns, list/insert/update/delete rows, pagination and text search.
- SQL editor: one statement at a time, 10-second statement timeout, 3-second lock timeout, and up to 500 result rows.
- SQL statements are parsed and restricted to the selected project schema; cross-schema references, schema changes, transaction control, and sensitive PostgreSQL functions are blocked.
- Query history is stored locally in the browser for the selected project.
- Responsive workspace UI for desktop, tablet and mobile.
- GitHub Actions checks Python compilation, frontend JavaScript syntax, SQL safety rules and PostgreSQL-backed API lifecycle tests using a disposable CI database.

### Database API
- `GET /api/projects/{project_id}/database/tables`
- `POST /api/projects/{project_id}/database/tables`
- `DELETE /api/projects/{project_id}/database/tables/{table_name}`
- `POST /api/projects/{project_id}/database/tables/{table_name}/columns`
- `PATCH /api/projects/{project_id}/database/tables/{table_name}/columns/{column_name}`
- `DELETE /api/projects/{project_id}/database/tables/{table_name}/columns/{column_name}`
- `GET /api/projects/{project_id}/database/tables/{table_name}/rows`
- `POST /api/projects/{project_id}/database/tables/{table_name}/rows`
- `PATCH /api/projects/{project_id}/database/tables/{table_name}/rows/{row_id}`
- `DELETE /api/projects/{project_id}/database/tables/{table_name}/rows/{row_id}`
- `POST /api/projects/{project_id}/sql/query`

All database and SQL editor endpoints require the server-side admin proxy authentication.

## Roadmap
1. Foundation and dashboard shell (complete)
2. PostgreSQL and project persistence (complete)
3. Table editor and SQL editor (implementation and verification)
4. Authentication and authorization
5. REST API and API keys
6. Object storage
7. Realtime
8. Edge functions
9. Monitoring, backups, and security hardening

