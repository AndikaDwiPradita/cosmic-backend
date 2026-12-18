import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import BigInteger, Integer, MetaData, String, Table, case, inspect, or_, select, update
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import APIRequestLog, ProjectAPIKey, User
from ..security import CurrentUser, require_project_role
from .database import schema_for, valid_identifier

management = APIRouter(prefix="/api/projects/{project_id}/api-keys", tags=["API Keys"])
rest = APIRouter(prefix="/v1/projects/{project_id}/rest", tags=["Auto-generated REST API"])


class APIKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(default_factory=lambda: ["read", "write"])
    rate_limit_per_minute: int = Field(default=120, ge=1, le=6000)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("scopes")
    @classmethod
    def validate_scopes(cls, value):
        if not value or len(set(value)) != len(value) or not set(value).issubset({"read", "write"}):
            raise ValueError("Scopes must contain read and/or write")
        return value


def _role(project_id: UUID, user: User, db: Session):
    return require_project_role(project_id, user, db, {"Owner", "Admin"})


def _key_info(key: ProjectAPIKey):
    return {
        "id": str(key.id),
        "name": key.name,
        "prefix": key.prefix,
        "scopes": key.scopes.split(","),
        "rate_limit_per_minute": key.rate_limit_per_minute,
        "last_used_at": key.last_used_at,
        "expires_at": key.expires_at,
        "revoked_at": key.revoked_at,
        "created_at": key.created_at,
    }


@management.get("")
def list_api_keys(project_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    keys = db.scalars(
        select(ProjectAPIKey)
        .where(ProjectAPIKey.project_id == project_id)
        .order_by(ProjectAPIKey.created_at.desc())
    ).all()
    return {"keys": [_key_info(key) for key in keys]}


@management.post("", status_code=status.HTTP_201_CREATED)
def create_api_key(project_id: UUID, payload: APIKeyCreate, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    raw = "cos_live_" + secrets.token_urlsafe(36)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Key name is required")

    key = ProjectAPIKey(
        project_id=project_id,
        created_by=user.id,
        name=name,
        prefix=raw[:20],
        key_hash=hashlib.sha256(raw.encode()).hexdigest(),
        scopes=",".join(payload.scopes),
        rate_limit_per_minute=payload.rate_limit_per_minute,
        expires_at=(
            datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)
            if payload.expires_in_days
            else None
        ),
    )
    db.add(key)
    db.commit()
    db.refresh(key)
    return {
        "key": raw,
        "warning": "Copy this key now. It will not be shown again.",
        "metadata": _key_info(key),
    }


@management.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_api_key(project_id: UUID, key_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    key = db.scalar(
        select(ProjectAPIKey).where(
            ProjectAPIKey.id == key_id,
            ProjectAPIKey.project_id == project_id,
        )
    )
    if key is None:
        raise HTTPException(status_code=404, detail="API key not found")
    if key.revoked_at is None:
        key.revoked_at = datetime.now(timezone.utc)
        db.commit()
    return None


@management.get("/logs")
def api_logs(
    project_id: UUID,
    user: CurrentUser,
    db: Session = Depends(get_db),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    _role(project_id, user, db)
    rows = db.scalars(
        select(APIRequestLog)
        .where(APIRequestLog.project_id == project_id)
        .order_by(APIRequestLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "logs": [
            {
                "id": str(row.id),
                "api_key_id": str(row.api_key_id) if row.api_key_id else None,
                "method": row.method,
                "path": row.path,
                "status_code": row.status_code,
                "duration_ms": row.duration_ms,
                "created_at": row.created_at,
            }
            for row in rows
        ],
        "limit": limit,
        "offset": offset,
    }


def authenticate_api_key(
    request: Request,
    project_id: UUID,
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    raw = x_api_key
    if not raw and authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
    if not raw or not raw.startswith("cos_live_"):
        raise HTTPException(status_code=401, detail="A valid Cosmic API key is required")

    digest = hashlib.sha256(raw.encode()).hexdigest()
    key = db.scalar(
        select(ProjectAPIKey).where(
            ProjectAPIKey.key_hash == digest,
            ProjectAPIKey.project_id == project_id,
        )
    )
    now = datetime.now(timezone.utc)
    if key is None or key.revoked_at is not None or (key.expires_at and key.expires_at <= now):
        raise HTTPException(status_code=401, detail="API key is invalid, revoked, or expired")

    required = "read" if request.method in {"GET", "HEAD"} else "write"
    if required not in key.scopes.split(","):
        raise HTTPException(status_code=403, detail=f"API key does not have {required} scope")

    expired_window = or_(
        ProjectAPIKey.window_started_at.is_(None),
        ProjectAPIKey.window_started_at <= now - timedelta(minutes=1),
    )
    stmt = (
        update(ProjectAPIKey)
        .where(ProjectAPIKey.id == key.id)
        .values(
            window_started_at=case(
                (expired_window, now),
                else_=ProjectAPIKey.window_started_at,
            ),
            request_count=case(
                (expired_window, 1),
                else_=ProjectAPIKey.request_count + 1,
            ),
            last_used_at=now,
        )
        .returning(ProjectAPIKey.request_count, ProjectAPIKey.rate_limit_per_minute)
    )
    count, maximum = db.execute(stmt).one()
    db.commit()
    if count > maximum:
        raise HTTPException(
            status_code=429,
            detail="API rate limit exceeded",
            headers={"Retry-After": "60"},
        )

    request.state.cosmic_api_key_id = key.id
    return key


def _serialize(value: Any):
    return jsonable_encoder(value)

def _table(db: Session, project_id: UUID, table_name: str) -> Table:
    valid_identifier(table_name, "Table name")
    schema = schema_for(project_id)
    try:
        return Table(table_name, MetaData(), schema=schema, autoload_with=db.connection())
    except SQLAlchemyError:
        raise HTTPException(status_code=404, detail="Table not found")


@rest.get("/tables")
def rest_tables(
    project_id: UUID,
    key: ProjectAPIKey = Depends(authenticate_api_key),
    db: Session = Depends(get_db),
):
    schema = schema_for(project_id)
    names = inspect(db.connection()).get_table_names(schema=schema)
    return {"schema": schema, "tables": sorted(names)}


@rest.get("/{table_name}")
def rest_select(
    project_id: UUID,
    table_name: str,
    key: ProjectAPIKey = Depends(authenticate_api_key),
    db: Session = Depends(get_db),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    table = _table(db, project_id, table_name)
    result = db.execute(select(table).limit(limit).offset(offset))
    return {
        "table": table_name,
        "data": [_serialize(dict(row)) for row in result.mappings().all()],
        "limit": limit,
        "offset": offset,
    }


@rest.post("/{table_name}", status_code=status.HTTP_201_CREATED)
def rest_insert(
    project_id: UUID,
    table_name: str,
    payload: dict[str, Any],
    key: ProjectAPIKey = Depends(authenticate_api_key),
    db: Session = Depends(get_db),
):
    table = _table(db, project_id, table_name)
    if not payload or not set(payload).issubset({column.name for column in table.columns}):
        raise HTTPException(status_code=422, detail="Payload contains unknown columns or is empty")
    try:
        row = db.execute(
            table.insert().values(**payload).returning(*table.columns)
        ).mappings().one()
        db.commit()
        return {"data": _serialize(dict(row))}
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Row violates a database constraint")
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not insert row")


def _primary_key(table: Table):
    columns = list(table.primary_key.columns)
    if len(columns) != 1:
        raise HTTPException(
            status_code=400,
            detail="REST update/delete requires exactly one primary key column",
        )
    return columns[0]


def _parse_primary_key(column, value: str):
    try:
        if isinstance(column.type, PGUUID):
            return UUID(value)
        if isinstance(column.type, (Integer, BigInteger)):
            return int(value)
        if isinstance(column.type, String):
            return value
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Invalid primary key value")
    raise HTTPException(
        status_code=400,
        detail="REST update/delete supports UUID, integer, or string primary keys",
    )


@rest.patch("/{table_name}/{row_id}")
def rest_update(
    project_id: UUID,
    table_name: str,
    row_id: str,
    payload: dict[str, Any],
    key: ProjectAPIKey = Depends(authenticate_api_key),
    db: Session = Depends(get_db),
):
    table = _table(db, project_id, table_name)
    if not payload or not set(payload).issubset({column.name for column in table.columns}):
        raise HTTPException(status_code=422, detail="Payload contains unknown columns or is empty")
    primary_key = _primary_key(table)
    try:
        row = db.execute(
            table.update()
            .where(primary_key == _parse_primary_key(primary_key, row_id))
            .values(**payload)
            .returning(*table.columns)
        ).mappings().first()
        if row is None:
            db.rollback()
            raise HTTPException(status_code=404, detail="Row not found")
        db.commit()
        return {"data": _serialize(dict(row))}
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Row violates a database constraint")
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not update row")


@rest.delete("/{table_name}/{row_id}", status_code=status.HTTP_204_NO_CONTENT)
def rest_delete(
    project_id: UUID,
    table_name: str,
    row_id: str,
    key: ProjectAPIKey = Depends(authenticate_api_key),
    db: Session = Depends(get_db),
):
    table = _table(db, project_id, table_name)
    primary_key = _primary_key(table)
    try:
        result = db.execute(
            table.delete().where(
                primary_key == _parse_primary_key(primary_key, row_id)
            )
        )
        if result.rowcount == 0:
            db.rollback()
            raise HTTPException(status_code=404, detail="Row not found")
        db.commit()
        return None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not delete row")
