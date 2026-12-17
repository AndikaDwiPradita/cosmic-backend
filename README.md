# Cosmic Backend

Personal Backend-as-a-Service project for the owner's own applications.

## Phase 1
Responsive monochrome dashboard and FastAPI health endpoint.

## Phase 2 — PostgreSQL and project persistence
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

## Roadmap
1. Foundation and dashboard shell
2. PostgreSQL and project persistence (current)
3. Table editor and SQL editor
4. Authentication and authorization
5. REST API and API keys
6. Object storage
7. Realtime
8. Edge functions
9. Monitoring, backups, and security hardening
