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

## Phase 4 — Authentication and authorization
- Public account registration, login, logout, refresh-token rotation, profile and password endpoints.
- Argon2 password hashing, short-lived JWT access tokens, hashed HttpOnly refresh sessions and password-change revocation.
- Project ownership and Owner/Admin/Developer/Viewer membership roles.
- Per-IP and per-email authentication throttling.

## Phase 5 — REST API and API keys
- Owner/Admin can create and revoke project-scoped API keys; raw secrets are returned once and only SHA-256 hashes are stored.
- Keys support read/write scopes, configurable per-minute limits, optional expiration and revocation.
- Auto REST endpoints are isolated to the selected project's private schema:
  - `GET /v1/projects/{project_id}/rest/tables`
  - `GET /v1/projects/{project_id}/rest/{table_name}?limit=100&offset=0`
  - `POST /v1/projects/{project_id}/rest/{table_name}`
  - `PATCH /v1/projects/{project_id}/rest/{table_name}/{row_id}`
  - `DELETE /v1/projects/{project_id}/rest/{table_name}/{row_id}`
- Send the project key using `X-API-Key: cos_live_...` or `Authorization: Bearer cos_live_...`.
- API usage logs are available to Owner/Admin at `GET /api/projects/{project_id}/api-keys/logs`.
- OpenAPI reference is generated at `/docs`; API key secrets are never included in logs or list responses.

## Roadmap

1. Foundation and dashboard shell — complete
2. PostgreSQL and project persistence — complete
3. Table editor and SQL editor — complete
4. Authentication and authorization — implemented and deployed
5. REST API and API keys — implemented and deployed
6. Object Storage — implemented and deployed; S3-compatible provider credentials required
7. Realtime — implemented and deployed
8. Edge Functions — implemented and deployed
9. Monitoring and audit — implemented and deployed
10. Encrypted Backup & Restore — streaming AES-256-GCM backups to S3-compatible storage, PostgreSQL advisory-lock daily scheduler, retention, and guarded restore utility; scheduler must be enabled and a successful backup run verified
11. Security Hardening — response security headers and optional trusted-host allowlist, plus operational security guidance
12. Dashboard & Developer Experience — project platform control plane for metrics, audit, storage buckets, Edge Functions, API keys, and runbook links

Phase 10–12 implementation is being delivered through the `phase-10-12/platform-completion` branch. A code change is not considered production-complete until CI passes, the PR is merged, Railway deployment is successful, and the daily scheduler reports a successful encrypted backup upload.


## Phase 6 — Object Storage

Cosmic Backend stores file bytes in an S3-compatible provider (Cloudflare R2, AWS S3, or another compatible service) and keeps project/bucket/object metadata in PostgreSQL. Each project is isolated under its own provider object-key prefix.

Configure these backend-only environment variables before using object storage:
- `COSMIC_S3_ENDPOINT_URL`: provider endpoint (Cloudflare R2 endpoint for R2; omit for AWS S3).
- `COSMIC_S3_REGION`: provider region (use `auto` for Cloudflare R2).
- `COSMIC_S3_ACCESS_KEY_ID` and `COSMIC_S3_SECRET_ACCESS_KEY`: private storage credentials.
- `COSMIC_STORAGE_BUCKET`: existing physical bucket in the provider.
- `COSMIC_MAX_UPLOAD_BYTES`: upload cap (default 25 MiB).
- `COSMIC_STORAGE_QUOTA_BYTES`: per-project quota (default 1 GiB).

### Storage endpoints
- `GET /api/projects/{project_id}/storage/buckets` — list logical buckets and usage.
- `POST /api/projects/{project_id}/storage/buckets` — create a logical bucket (Owner/Admin).
- `GET /api/projects/{project_id}/storage/buckets/{bucket_name}/objects` — list object metadata.
- `DELETE /api/projects/{project_id}/storage/buckets/{bucket_name}` — delete an empty bucket.
- `PUT /v1/projects/{project_id}/storage/{bucket_name}/{object_key}` — upload a file (project API key with write scope; multipart field `file`).
- `GET /v1/projects/{project_id}/storage/{bucket_name}/{object_key}` — download a file (read scope).
- `DELETE /v1/projects/{project_id}/storage/{bucket_name}/{object_key}` — delete a file (write scope).

The physical provider bucket is shared; project UUID prefixes prevent cross-project key collisions. API keys and provider credentials are never returned by storage endpoints. Maximum upload size defaults to 25 MiB.


## Phase 7 — Realtime

Realtime uses WebSockets and PostgreSQL LISTEN/NOTIFY for cross-instance broadcast delivery. No additional Redis service or external realtime provider is required.

### WebSocket connection
- Connect to `/v1/realtime/{project_id}?channel={channel}`.
- The client must offer WebSocket subprotocols `cosmic-realtime` and the project API key (for example, `cos_live_...`). The server selects `cosmic-realtime`; the key is not placed in the URL.
- Keys require the `read` scope to connect. The `write` scope is additionally required to publish broadcasts.
- Channel names allow 1-100 letters, numbers, underscores, periods, colons, and hyphens. The default channel is `default`.
- A successful connection receives a `ready` message. Broadcasts are JSON messages with `type: "broadcast"`, `event`, and optional `payload`.
- Messages are limited to 7.5 KB. Broadcasts are ephemeral and delivered to currently connected clients subscribed to the same project and channel; they are not persisted.
- Realtime authentication uses the project's existing API key expiration, revocation, and read/write scopes.


## Phase 8 — Edge Functions

Project-scoped JavaScript/TypeScript functions execute in a fresh Deno process for every invocation. The runtime grants read access only to its temporary invocation directory and denies network, environment, subprocess, filesystem-write, FFI, and system permissions. Each invocation has a 10-second timeout, a 64 KB request/source limit, and a 1 MB response limit.

### Management endpoints (JWT; Owner/Admin/Developer)
- `GET /api/projects/{project_id}/functions` — list functions.
- `POST /api/projects/{project_id}/functions` — create a function with `name`, `slug`, and `code`.
- `GET /api/projects/{project_id}/functions/{function_id}` — read source and metadata.
- `PATCH /api/projects/{project_id}/functions/{function_id}` — update name, source, or enabled state.
- `DELETE /api/projects/{project_id}/functions/{function_id}` — delete function and related secrets/logs.
- `PUT /api/projects/{project_id}/functions/{function_id}/secrets` — replace encrypted secrets.
- `GET /api/projects/{project_id}/functions/{function_id}/secrets` — list secret names only.
- `GET /api/projects/{project_id}/functions/{function_id}/invocations` — recent invocation logs.

### Public invocation endpoint (project API key)
- `GET|POST|PUT|PATCH|DELETE /v1/functions/{project_id}/{slug}`
- Send `X-API-Key: cos_live_...` or `Authorization: Bearer cos_live_...`.
- Function source must export a default handler: `export default async function handler(request, context) { ... }`.
- `request` is a Web Request. `context.env` contains configured secrets. Return a Web Response or a JSON-serializable value.

### Required deployment configuration
- `COSMIC_FUNCTIONS_ENCRYPTION_KEY`: Fernet key used to encrypt function secrets at rest. Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep the same key permanently; losing it makes stored secrets unreadable.
- `COSMIC_DENO_PATH`: optional Deno binary path; defaults to `deno`. The API Docker image installs Deno automatically.

The runtime is deliberately network-disabled in this initial release. Functions cannot call external APIs or access project databases directly; they can process incoming requests and return responses. This is a managed isolated function runtime on the API service, not a globally distributed edge network.


## Unified MCP Server

Cosmic Backend exposes a single authenticated MCP Streamable HTTP endpoint at `/mcp`. It provides tools for projects, database tables and SQL, REST rows, object storage metadata, API keys, Edge Functions, monitoring, and audit logs. See [`docs/unified-mcp-server.md`](docs/unified-mcp-server.md) for client setup, authentication, and the complete tool list.


## MCP OAuth 2.1 account login

The unified MCP server supports browser-based OAuth 2.1 Authorization Code authentication for public clients. It uses mandatory PKCE S256, Protected Resource Metadata, Authorization Server Metadata, Dynamic Client Registration, resource-bound access tokens, and rotating refresh tokens. Users authenticate with their existing Cosmic Backend account; no project API key is required for management tools.

- MCP URL: `https://cosmic-backend-api-production.up.railway.app/mcp/`
- Protected Resource Metadata: `/.well-known/oauth-protected-resource`
- Authorization Server Metadata: `/.well-known/oauth-authorization-server`
- Migration: `0008_mcp_oauth`

Configure the MCP URL in an OAuth-capable client and choose browser/OAuth authentication. See [unified MCP documentation](docs/unified-mcp-server.md).
