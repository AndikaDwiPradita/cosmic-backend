# Phase 10 — Encrypted Backup & Restore

## Scheduled database backup worker

The worker is a separate Railway cron service built from the same repository with root directory `/backend` and start command `python -m app.backup_runner`. It uses `pg_dump -Fc`, encrypts the dump with streaming AES-256-GCM, and uploads the encrypted object plus a JSON manifest to the configured S3-compatible bucket (Backblaze B2 is supported).

Required worker variables:
- `DATABASE_URL`: reference to the production PostgreSQL service.
- `COSMIC_S3_ENDPOINT_URL`, `COSMIC_S3_REGION`, `COSMIC_S3_ACCESS_KEY_ID`, `COSMIC_S3_SECRET_ACCESS_KEY`, `COSMIC_STORAGE_BUCKET`: private S3-compatible provider settings.
- `COSMIC_BACKUP_ENCRYPTION_KEY`: URL-safe base64 key decoding to 32 random bytes. Keep it permanently; losing it makes backups unrecoverable.

Optional settings:
- `COSMIC_BACKUP_PREFIX` (default `cosmic-backups`).
- `COSMIC_BACKUP_RETENTION_DAYS` (default 30; allowed 7–3650).

The worker is intended to run as a Railway Cron service (for example, daily at 02:00 UTC). It does not run as an in-process API scheduler, avoiding duplicate jobs when API replicas scale. A successful run uploads the encrypted dump first, then its manifest, then prunes expired backup objects. A failed upload exits non-zero so Railway reports a failed cron execution.

## Restore

Restore is deliberately operator-triggered, not exposed as an HTTP endpoint. Run `python -m app.backup_restore` in the worker environment only after setting:
- `COSMIC_BACKUP_OBJECT_KEY` to the exact encrypted object key.
- `COSMIC_RESTORE_TARGET_DATABASE_URL` to a separate target database.
- `COSMIC_RESTORE_CONFIRM=RESTORE_TO_TARGET_DATABASE`.

The restore tool refuses to use the worker's source `DATABASE_URL` as the target. It downloads and authenticates/decrypts the backup, then runs `pg_restore --clean --if-exists --no-owner --no-acl --exit-on-error`. Validate schema, row counts, ownership, and application behavior before switching production traffic.

## Scope and limitations

- PostgreSQL database dumps do not contain object-storage file bytes. B2 bucket replication/versioning or a separate object export remains a separate storage-provider policy.
- A backup is not considered recoverable until restored to a separate database and validated.
- Keep the encryption key and provider credentials in Railway variables, never in source control or logs.
- Cron execution and a restore are separate operational events; a deployment being healthy does not prove a scheduled backup succeeded.
