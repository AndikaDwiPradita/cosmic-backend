"""Explicit, operator-invoked restore from an encrypted Cosmic Backend backup."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

import boto3

from app.backup_crypto import decrypt_file


def main() -> None:
    if os.getenv("COSMIC_RESTORE_CONFIRM") != "RESTORE_TO_TARGET_DATABASE":
        raise SystemExit("Refusing restore: set COSMIC_RESTORE_CONFIRM=RESTORE_TO_TARGET_DATABASE explicitly.")
    target = os.getenv("COSMIC_RESTORE_TARGET_DATABASE_URL", "").strip()
    object_key = os.getenv("COSMIC_BACKUP_OBJECT_KEY", "").strip()
    if not target or not object_key:
        raise SystemExit("COSMIC_RESTORE_TARGET_DATABASE_URL and COSMIC_BACKUP_OBJECT_KEY are required.")
    source = os.getenv("DATABASE_URL", "").strip()
    def database_identity(value: str):
        parsed = urlsplit(value)
        return (parsed.hostname, parsed.port, unquote(parsed.path), unquote(parsed.username or ""))
    if source and database_identity(target) == database_identity(source):
        raise SystemExit("Refusing to restore into the worker's source database. Use a separate target database.")
    parsed_target = urlsplit(target)
    target_scheme = parsed_target.scheme.replace("+psycopg", "").replace("+asyncpg", "")
    target = urlunsplit((target_scheme, parsed_target.netloc, parsed_target.path, parsed_target.query, parsed_target.fragment))
    endpoint = os.environ["COSMIC_S3_ENDPOINT_URL"]
    region = os.environ["COSMIC_S3_REGION"]
    bucket = os.environ["COSMIC_STORAGE_BUCKET"]
    client = boto3.client(
        "s3", endpoint_url=endpoint, region_name=region,
        aws_access_key_id=os.environ["COSMIC_S3_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["COSMIC_S3_SECRET_ACCESS_KEY"],
    )
    with tempfile.TemporaryDirectory(prefix="cosmic-db-restore-") as folder:
        root = Path(folder)
        encrypted = root / "backup.dump.enc"
        dump = root / "backup.dump"
        client.download_file(bucket, object_key, str(encrypted))
        decrypt_file(encrypted, dump)
        subprocess.run([
            "pg_restore", "--clean", "--if-exists", "--no-owner", "--no-acl",
            "--exit-on-error", "--dbname", target, str(dump),
        ], check=True)
    print("Restore completed. Validate schema, row counts, roles, and application behavior before switching traffic.")


if __name__ == "__main__":
    main()
