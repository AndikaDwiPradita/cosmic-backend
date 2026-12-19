# Phase 9 — Monitoring, Audit & Operations

## Project monitoring

Authenticated project Owners and Admins can read the monitoring overview:

`GET /api/projects/{project_id}/monitoring/overview?hours=24`

The response summarizes request volume, HTTP 5xx count, average request duration, status-code distribution, and Edge Function invocation metrics. The time window is 1–720 hours.

## Audit trail

Mutating project API and project-scoped REST/Function requests create audit events. The log stores actor type, user/API-key identifiers where available, method, resource path, response status, timestamp, and a SHA-256 hash of the client IP. It never stores request bodies, credentials, cookies, or API key values.

`GET /api/projects/{project_id}/monitoring/audit?limit=100&offset=0`

Only project Owners and Admins can view audit events.

## Log retention

Owners and Admins can remove old project logs:

`DELETE /api/projects/{project_id}/monitoring/logs?retention_days=90`

Retention can be set from 30 to 3650 days. This removes old API request logs, audit events, and Edge Function invocation logs for that project. The operation is irreversible.

## Health and deployment checks

- `GET /health` checks API process availability and PostgreSQL connectivity.
- Railway deployment state and replica health should be checked after every release.
- GitHub Actions runs Python compilation, all Alembic migrations, and backend tests against PostgreSQL 16 before merge.

## Backup and recovery boundary

The application does not claim to provide automatic off-site database backups. Keep Railway/PostgreSQL provider backups enabled where available and maintain an independent encrypted `pg_dump` copy. Store backup credentials outside the repository and outside chat. A backup is only considered recoverable after a restore to a separate database and schema/data validation. Object Storage files require a separate provider-level backup or replication policy; database dumps do not contain object bytes.

## Security notes

- Monitoring and audit endpoints require an authenticated project Owner/Admin.
- API request logs and audit events exclude request bodies and raw secrets.
- IP addresses are hashed before persistence.
- Log cleanup is project-scoped and explicitly invoked; no hidden background deletion occurs.
- Existing authentication/API-key throttles remain in place. Distributed rate limiting across multiple API replicas is not provided by the current database-backed per-key counter in all code paths; monitor usage and scale deliberately.
