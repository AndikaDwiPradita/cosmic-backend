# Phase 10 — Encrypted Backup & Restore

## Scheduled database backup worker

The API can run the scheduler in its existing Railway service, avoiding a separate service and additional plan resources. Enable it with `COSMIC_BACKUP_SCHEDULE_ENABLED=true`; set `COSMIC_BACKUP_UTC_HOUR=2` for a daily 02:00 UTC target. The scheduler checks once per minute and uses a PostgreSQL advisory lock so only one API replica performs the backup. It checks the remote bucket and skips if a backup newer than 23 hours already exists. The same runner can also be invoked as a separate Railway Cron service with `python -m app.backup_runner` if resources are available. It uses `pg_dump -Fc`, encrypts the dump with streaming AES-256-GCM, and uploads the encrypted object plus a JSON manifest to the configured S3-compatible bucket (Backblaze B2 is supported).

Required API service variables:
- `DATABASE_URL`: reference to the production PostgreSQL service.
- `COSMIC_S3_ENDPOINT_URL`, `COSMIC_S3_REGION`, `COSMIC_S3_ACCESS_KEY_ID`, `COSMIC_S3_SECRET_ACCESS_KEY`, `COSMIC_STORAGE_BUCKET`: private S3-compatible provider settings.
- `COSMIC_BACKUP_ENCRYPTION_KEY`: URL-safe base64 key decoding to 32 random bytes. Keep it permanently; losing it makes backups unrecoverable.

Optional settings:
- `COSMIC_BACKUP_SCHEDULE_ENABLED=true` to enable the scheduler.
- `COSMIC_BACKUP_UTC_HOUR` (default 2; 0–23 UTC).
- `COSMIC_BACKUP_PREFIX` (default `cosmic-backups`).
- `COSMIC_BACKUP_RETENTION_DAYS` (default 30; allowed 7–3650).

The API scheduler runs only when explicitly enabled. It uses a PostgreSQL session advisory lock to serialize the backup across API replicas. A successful run uploads the encrypted dump first, then its manifest, then prunes expired backup objects. Failures are logged and retried on the next minute check; the scheduler will not consider a backup complete unless both the encrypted object and its manifest exist.

## Restore

Restore is deliberately operator-triggered, not exposed as an HTTP endpoint. Run `python -m app.backup_restore` in the backend environment only after setting:
- `COSMIC_BACKUP_OBJECT_KEY` to the exact encrypted object key.
- `COSMIC_RESTORE_TARGET_DATABASE_URL` to a separate target database.
- `COSMIC_RESTORE_CONFIRM=RESTORE_TO_TARGET_DATABASE`.

The restore tool refuses to use the API service's source `DATABASE_URL` as the target, including equivalent URLs with a different PostgreSQL driver scheme. It downloads and authenticates/decrypts the backup, then runs `pg_restore --clean --if-exists --no-owner --no-acl --exit-on-error`. Validate schema, row counts, ownership, and application behavior before switching production traffic.

## Scope and limitations

- PostgreSQL database dumps do not contain object-storage file bytes. B2 bucket replication/versioning or a separate object export remains a separate storage-provider policy.
- A backup is not considered recoverable until restored to a separate database and validated.
- Keep the encryption key and provider credentials in Railway variables, never in source control or logs.
- Scheduled execution and a restore are separate operational events; a deployment being healthy does not prove a scheduled backup succeeded.
