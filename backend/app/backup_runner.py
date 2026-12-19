"""Railway Cron entrypoint: create encrypted PostgreSQL backups in S3-compatible storage."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import boto3

from app.backup_crypto import encrypt_file


def required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Required backup setting {name} is missing")
    return value


def pg_dump_url(value: str) -> str:
    parsed = urlsplit(value)
    scheme = parsed.scheme.replace("+psycopg", "").replace("+asyncpg", "")
    return urlunsplit((scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment))


def main(force: bool = True) -> dict[str, object]:
    database_url = required("DATABASE_URL")
    endpoint = required("COSMIC_S3_ENDPOINT_URL")
    if "://" not in endpoint:
        endpoint = "https://" + endpoint
    region = required("COSMIC_S3_REGION")
    access_key = required("COSMIC_S3_ACCESS_KEY_ID")
    secret_key = required("COSMIC_S3_SECRET_ACCESS_KEY")
    bucket = required("COSMIC_STORAGE_BUCKET")
    retention_days = int(os.getenv("COSMIC_BACKUP_RETENTION_DAYS", "30"))
    if not 7 <= retention_days <= 3650:
        raise RuntimeError("COSMIC_BACKUP_RETENTION_DAYS must be between 7 and 3650")

    client = boto3.client(
        "s3", endpoint_url=endpoint, region_name=region,
        aws_access_key_id=access_key, aws_secret_access_key=secret_key,
    )
    now = datetime.now(timezone.utc)
    print(json.dumps({"status": "starting", "timestamp": now.isoformat(), "bucket": bucket}), flush=True)
    if not force:
        prefix = os.getenv("COSMIC_BACKUP_PREFIX", "cosmic-backups").strip("/") or "cosmic-backups"
        latest = None
        existing_keys = set()
        backup_objects = []
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix + "/"):
            for item in page.get("Contents", []):
                existing_keys.add(item["Key"])
                if item["Key"].endswith(".dump.enc"):
                    backup_objects.append(item)
        for item in backup_objects:
            if item["Key"] + ".json" in existing_keys and (latest is None or item["LastModified"] > latest):
                latest = item["LastModified"]
        if latest and now - latest.astimezone(timezone.utc) < timedelta(hours=23):
            result = {"status": "skipped", "reason": "A recent backup already exists", "latest_backup_at": latest.isoformat()}
            print(json.dumps(result), flush=True)
            return result
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    backup_id = str(uuid4())
    prefix = os.getenv("COSMIC_BACKUP_PREFIX", "cosmic-backups").strip("/") or "cosmic-backups"
    object_key = f"{prefix}/{stamp}-{backup_id}.dump.enc"
    manifest_key = object_key + ".json"

    print(json.dumps({"status": "dumping_database"}), flush=True)
    with tempfile.TemporaryDirectory(prefix="cosmic-db-backup-") as folder:
        root = Path(folder)
        dump_path = root / "database.dump"
        encrypted_path = root / "database.dump.enc"
        subprocess.run(
            ["pg_dump", "--format=custom", "--no-owner", "--no-acl", "--file", str(dump_path), pg_dump_url(database_url)],
            check=True, stdout=subprocess.DEVNULL,
        )
        digest = hashlib.sha256()
        with dump_path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        encrypt_file(dump_path, encrypted_path)
        size = encrypted_path.stat().st_size
        print(json.dumps({"status": "uploading_encrypted_backup", "object_key": object_key, "encrypted_size_bytes": size}), flush=True)
        client.upload_file(str(encrypted_path), bucket, object_key, ExtraArgs={"ContentType": "application/octet-stream"})
        manifest = {
            "format": "cosmic-postgres-backup-v1",
            "backup_id": backup_id,
            "created_at": now.isoformat(),
            "object_key": object_key,
            "encrypted_size_bytes": size,
            "database_dump_sha256": digest.hexdigest(),
            "encryption": "AES-256-GCM",
            "restore_tool": "python -m app.backup_restore",
        }
        client.put_object(
            Bucket=bucket, Key=manifest_key,
            Body=json.dumps(manifest, separators=(",", ":")).encode(),
            ContentType="application/json",
        )

    cutoff = now - timedelta(days=retention_days)
    paginator = client.get_paginator("list_objects_v2")
    expired: list[str] = []
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix + "/"):
        for item in page.get("Contents", []):
            if item["Key"].endswith(".dump.enc") and item["LastModified"].astimezone(timezone.utc) < cutoff:
                expired.extend([item["Key"], item["Key"] + ".json"])
    for key in expired:
        client.delete_object(Bucket=bucket, Key=key)

    result = {
        "status": "success", "backup_id": backup_id, "object_key": object_key,
        "encrypted_size_bytes": size, "retention_days": retention_days,
        "expired_objects_deleted": len(expired),
    }
    print(json.dumps(result), flush=True)
    return result


if __name__ == "__main__":
    main()
