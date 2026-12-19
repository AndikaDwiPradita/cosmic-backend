import os
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import StorageBucket, StorageObject, ProjectAPIKey
from ..security import CurrentUser, require_project_role
from .api import authenticate_api_key

router = APIRouter(tags=["Object Storage"])
management = APIRouter(prefix="/api/projects/{project_id}/storage", tags=["Object Storage"])
objects = APIRouter(prefix="/v1/projects/{project_id}/storage", tags=["Object Storage API"])

BUCKET_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
MAX_UPLOAD_BYTES = int(os.getenv("COSMIC_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))


class BucketCreate(BaseModel):
    name: str = Field(min_length=3, max_length=63)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip().lower()
        if not BUCKET_PATTERN.fullmatch(value):
            raise ValueError("Bucket names must be 3-63 lowercase letters, numbers or hyphens")
        return value


def storage_client():
    endpoint = os.getenv("COSMIC_S3_ENDPOINT_URL", "").strip() or None
    if endpoint and "://" not in endpoint:
        endpoint = "https://" + endpoint
    access = os.getenv("COSMIC_S3_ACCESS_KEY_ID", "").strip()
    secret = os.getenv("COSMIC_S3_SECRET_ACCESS_KEY", "").strip()
    bucket = os.getenv("COSMIC_STORAGE_BUCKET", "").strip()
    region = os.getenv("COSMIC_S3_REGION", "auto").strip() or "auto"
    if not access or not secret or not bucket:
        raise HTTPException(
            status_code=503,
            detail="Object storage is not configured. Set COSMIC_S3_ACCESS_KEY_ID, COSMIC_S3_SECRET_ACCESS_KEY and COSMIC_STORAGE_BUCKET.",
        )
    try:
        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access,
            aws_secret_access_key=secret,
            region_name=region,
        ), bucket
    except (BotoCoreError, ValueError):
        raise HTTPException(status_code=503, detail="Object storage provider is unavailable")


def validate_object_key(value: str) -> str:
    if not value or len(value.encode("utf-8")) > 1024 or value.startswith("/") or "\x00" in value:
        raise HTTPException(status_code=422, detail="Invalid object key")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise HTTPException(status_code=422, detail="Object key contains an invalid path segment")
    return value


def project_role(project_id: UUID, user: CurrentUser, db: Session):
    return require_project_role(project_id, user, db, {"Owner", "Admin"})


def get_bucket(db: Session, project_id: UUID, name: str) -> StorageBucket:
    bucket = db.scalar(
        select(StorageBucket).where(
            StorageBucket.project_id == project_id,
            StorageBucket.name == name,
        )
    )
    if bucket is None:
        raise HTTPException(status_code=404, detail="Storage bucket not found")
    return bucket


def object_info(item: StorageObject) -> dict[str, Any]:
    return {
        "key": item.object_key,
        "size": item.size_bytes,
        "content_type": item.content_type,
        "etag": item.etag,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


@management.get("/buckets")
def list_buckets(project_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    project_role(project_id, user, db)
    rows = db.execute(
        select(
            StorageBucket,
            func.count(StorageObject.id),
            func.coalesce(func.sum(StorageObject.size_bytes), 0),
        )
        .outerjoin(StorageObject, StorageObject.bucket_id == StorageBucket.id)
        .where(StorageBucket.project_id == project_id)
        .group_by(StorageBucket.id)
        .order_by(StorageBucket.created_at.desc())
    ).all()
    return {
        "buckets": [
            {
                "id": str(bucket.id),
                "name": bucket.name,
                "created_at": bucket.created_at,
                "object_count": count,
                "size_bytes": total,
            }
            for bucket, count, total in rows
        ]
    }


@management.post("/buckets", status_code=status.HTTP_201_CREATED)
def create_bucket(project_id: UUID, payload: BucketCreate, user: CurrentUser, db: Session = Depends(get_db)):
    project_role(project_id, user, db)
    storage_client()
    bucket = StorageBucket(project_id=project_id, name=payload.name)
    db.add(bucket)
    try:
        db.commit()
        db.refresh(bucket)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A bucket with this name already exists")
    return {"id": str(bucket.id), "name": bucket.name, "created_at": bucket.created_at}


@management.get("/buckets/{bucket_name}/objects")
def list_objects(
    project_id: UUID,
    bucket_name: str,
    user: CurrentUser,
    db: Session = Depends(get_db),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    prefix: str | None = Query(default=None, max_length=1024),
):
    project_role(project_id, user, db)
    bucket = get_bucket(db, project_id, bucket_name)
    stmt = select(StorageObject).where(StorageObject.bucket_id == bucket.id)
    if prefix:
        stmt = stmt.where(StorageObject.object_key.startswith(prefix))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(StorageObject.object_key).limit(limit).offset(offset)).all()
    return {"bucket": bucket.name, "objects": [object_info(item) for item in rows], "total": total, "limit": limit, "offset": offset}


@management.delete("/buckets/{bucket_name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bucket(project_id: UUID, bucket_name: str, user: CurrentUser, db: Session = Depends(get_db)):
    project_role(project_id, user, db)
    bucket = get_bucket(db, project_id, bucket_name)
    if db.scalar(select(func.count()).select_from(StorageObject).where(StorageObject.bucket_id == bucket.id)):
        raise HTTPException(status_code=409, detail="Bucket must be empty before it can be deleted")
    db.delete(bucket)
    db.commit()
    return None


@objects.put("/{bucket_name}/{object_key:path}", status_code=status.HTTP_201_CREATED)
def upload_object(
    project_id: UUID,
    bucket_name: str,
    object_key: str,
    file: UploadFile = File(...),
    key: ProjectAPIKey = Depends(authenticate_api_key),
    db: Session = Depends(get_db),
):
    bucket = get_bucket(db, project_id, bucket_name)
    object_key = validate_object_key(object_key)
    body = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"Maximum upload size is {MAX_UPLOAD_BYTES} bytes")
    content_type = (file.content_type or "application/octet-stream")[:255]
    quota_bytes = int(os.getenv("COSMIC_STORAGE_QUOTA_BYTES", str(1024 * 1024 * 1024)))
    current_size = db.scalar(
        select(func.coalesce(func.sum(StorageObject.size_bytes), 0)).where(
            StorageObject.project_id == project_id
        )
    ) or 0
    existing = db.scalar(
        select(StorageObject).where(
            StorageObject.bucket_id == bucket.id,
            StorageObject.object_key == object_key,
        )
    )
    previous_size = existing.size_bytes if existing else 0
    if current_size - previous_size + len(body) > quota_bytes:
        raise HTTPException(status_code=413, detail="Project object storage quota exceeded")
    client, physical_bucket = storage_client()
    full_key = f"{project_id.hex}/{bucket.name}/{object_key}"
    old_body = None
    old_content_type = None
    if existing is not None:
        try:
            previous = client.get_object(Bucket=physical_bucket, Key=full_key)
            old_body = previous["Body"].read(MAX_UPLOAD_BYTES + 1)
            if len(old_body) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=409, detail="Existing object exceeds the current upload cap; delete it before replacing")
            old_content_type = previous.get("ContentType", existing.content_type)
        except (BotoCoreError, ClientError):
            raise HTTPException(status_code=502, detail="Existing object could not be safely replaced")
    try:
        response = client.put_object(
            Bucket=physical_bucket,
            Key=full_key,
            Body=body,
            ContentType=content_type,
        )
    except (BotoCoreError, ClientError):
        raise HTTPException(status_code=502, detail="Object storage provider rejected the upload")

    item = existing
    now = datetime.now(timezone.utc)
    if item is None:
        item = StorageObject(
            project_id=project_id,
            bucket_id=bucket.id,
            object_key=object_key,
            content_type=content_type,
            size_bytes=len(body),
            etag=str(response.get("ETag", "")).strip('"'),
            created_at=now,
            updated_at=now,
        )
        db.add(item)
    else:
        item.content_type = content_type
        item.size_bytes = len(body)
        item.etag = str(response.get("ETag", "")).strip('"')
        item.updated_at = now
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        try:
            if old_body is not None:
                client.put_object(
                    Bucket=physical_bucket,
                    Key=full_key,
                    Body=old_body,
                    ContentType=old_content_type or "application/octet-stream",
                )
            else:
                client.delete_object(Bucket=physical_bucket, Key=full_key)
        except (BotoCoreError, ClientError):
            raise HTTPException(status_code=502, detail="Upload failed and storage rollback needs attention")
        raise HTTPException(status_code=500, detail="Upload metadata could not be saved")
    return {"bucket": bucket.name, **object_info(item)}


@objects.get("/{bucket_name}/{object_key:path}")
def download_object(
    project_id: UUID,
    bucket_name: str,
    object_key: str,
    key: ProjectAPIKey = Depends(authenticate_api_key),
    db: Session = Depends(get_db),
):
    bucket = get_bucket(db, project_id, bucket_name)
    object_key = validate_object_key(object_key)
    item = db.scalar(
        select(StorageObject).where(
            StorageObject.bucket_id == bucket.id,
            StorageObject.object_key == object_key,
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Object not found")
    client, physical_bucket = storage_client()
    try:
        result = client.get_object(Bucket=physical_bucket, Key=f"{project_id.hex}/{bucket.name}/{object_key}")
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in {"NoSuchKey", "404", "NotFound"}:
            raise HTTPException(status_code=404, detail="Object not found in storage provider")
        raise HTTPException(status_code=502, detail="Object storage provider failed to download the object")
    except BotoCoreError:
        raise HTTPException(status_code=502, detail="Object storage provider is unavailable")
    filename = object_key.rsplit("/", 1)[-1].replace('"', "")
    headers = {
        "Content-Length": str(result.get("ContentLength", item.size_bytes)),
        "Content-Disposition": f'attachment; filename="{filename}"',
        "ETag": str(result.get("ETag", item.etag or "")).strip('"'),
        "Cache-Control": "private, no-store",
    }
    return StreamingResponse(result["Body"], media_type=item.content_type, headers=headers)


@objects.delete("/{bucket_name}/{object_key:path}", status_code=status.HTTP_204_NO_CONTENT)
def delete_object(
    project_id: UUID,
    bucket_name: str,
    object_key: str,
    key: ProjectAPIKey = Depends(authenticate_api_key),
    db: Session = Depends(get_db),
):
    bucket = get_bucket(db, project_id, bucket_name)
    object_key = validate_object_key(object_key)
    item = db.scalar(
        select(StorageObject).where(
            StorageObject.bucket_id == bucket.id,
            StorageObject.object_key == object_key,
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Object not found")
    client, physical_bucket = storage_client()
    try:
        client.delete_object(Bucket=physical_bucket, Key=f"{project_id.hex}/{bucket.name}/{object_key}")
    except (BotoCoreError, ClientError):
        raise HTTPException(status_code=502, detail="Object storage provider failed to delete the object")
    db.delete(item)
    db.commit()
    return None
