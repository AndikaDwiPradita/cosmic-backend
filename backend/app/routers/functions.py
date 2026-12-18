import asyncio
import hashlib
import json
import os
import re
import secrets
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import EdgeFunction, FunctionSecret, FunctionInvocation, ProjectAPIKey, User
from ..security import CurrentUser, require_project_role

management = APIRouter(prefix="/api/projects/{project_id}/functions", tags=["Edge Functions"])
invoke = APIRouter(tags=["Edge Functions"])
SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,62}$")
MAX_SOURCE_BYTES = 64 * 1024
MAX_INPUT_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_EXECUTION_SECONDS = 10


class FunctionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    slug: str = Field(min_length=2, max_length=63)
    code: str = Field(min_length=1, max_length=MAX_SOURCE_BYTES)
    enabled: bool = True

    @field_validator("slug")
    @classmethod
    def valid_slug(cls, value):
        if not SLUG_RE.fullmatch(value):
            raise ValueError("Slug must be lowercase letters, numbers, and hyphens; start with a letter")
        return value

    @field_validator("code")
    @classmethod
    def valid_code(cls, value):
        if len(value.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise ValueError("Function source exceeds 64 KB")
        if "export default" not in value:
            raise ValueError("Function source must provide a default export handler")
        return value


class FunctionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    code: str | None = Field(default=None, min_length=1, max_length=MAX_SOURCE_BYTES)
    enabled: bool | None = None

    @field_validator("code")
    @classmethod
    def valid_code(cls, value):
        if value is not None and ("export default" not in value or len(value.encode("utf-8")) > MAX_SOURCE_BYTES):
            raise ValueError("Source must be at most 64 KB and provide a default export handler")
        return value


class SecretInput(BaseModel):
    values: dict[str, str]

    @field_validator("values")
    @classmethod
    def validate_values(cls, value):
        if len(value) > 30:
            raise ValueError("Maximum 30 secrets per function")
        for key, secret in value.items():
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", key):
                raise ValueError("Secret names must use uppercase letters, numbers, and underscores")
            if len(secret) > 4096:
                raise ValueError("Secret values are limited to 4 KB")
        return value


def _role(project_id: UUID, user: User, db: Session):
    return require_project_role(project_id, user, db, {"Owner", "Admin", "Developer"})


def _function_info(item: EdgeFunction):
    return {
        "id": str(item.id), "name": item.name, "slug": item.slug,
        "enabled": item.enabled, "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def _cipher() -> Fernet:
    key = os.getenv("COSMIC_FUNCTIONS_ENCRYPTION_KEY", "").strip()
    if not key:
        raise HTTPException(status_code=503, detail="Function secrets are not configured")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError):
        raise HTTPException(status_code=503, detail="Function secrets encryption key is invalid")


@management.get("")
def list_functions(project_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    rows = db.scalars(select(EdgeFunction).where(EdgeFunction.project_id == project_id).order_by(EdgeFunction.created_at.desc())).all()
    return {"functions": [_function_info(row) for row in rows]}


@management.post("", status_code=status.HTTP_201_CREATED)
def create_function(project_id: UUID, payload: FunctionCreate, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    item = EdgeFunction(project_id=project_id, name=payload.name.strip(), slug=payload.slug, code=payload.code, enabled=payload.enabled)
    if not item.name:
        raise HTTPException(status_code=422, detail="Function name is required")
    db.add(item)
    try:
        db.commit()
        db.refresh(item)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A function with this slug already exists")
    return _function_info(item)


@management.get("/{function_id}")
def get_function(project_id: UUID, function_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    item = db.scalar(select(EdgeFunction).where(EdgeFunction.id == function_id, EdgeFunction.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Function not found")
    return {**_function_info(item), "code": item.code}


@management.patch("/{function_id}")
def update_function(project_id: UUID, function_id: UUID, payload: FunctionUpdate, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    item = db.scalar(select(EdgeFunction).where(EdgeFunction.id == function_id, EdgeFunction.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Function not found")
    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is not None:
        changes["name"] = changes["name"].strip()
        if not changes["name"]:
            raise HTTPException(status_code=422, detail="Function name is required")
    for key, value in changes.items():
        setattr(item, key, value)
    db.commit()
    db.refresh(item)
    return _function_info(item)


@management.delete("/{function_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_function(project_id: UUID, function_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    item = db.scalar(select(EdgeFunction).where(EdgeFunction.id == function_id, EdgeFunction.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Function not found")
    db.delete(item)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@management.put("/{function_id}/secrets")
def replace_secrets(project_id: UUID, function_id: UUID, payload: SecretInput, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    item = db.scalar(select(EdgeFunction).where(EdgeFunction.id == function_id, EdgeFunction.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Function not found")
    cipher = _cipher()
    db.query(FunctionSecret).filter(FunctionSecret.function_id == item.id).delete(synchronize_session=False)
    for name, value in payload.values.items():
        db.add(FunctionSecret(function_id=item.id, name=name, encrypted_value=cipher.encrypt(value.encode()).decode()))
    db.commit()
    return {"saved": len(payload.values), "warning": "Secret values are write-only and will never be returned."}


@management.get("/{function_id}/secrets")
def list_secret_names(project_id: UUID, function_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    _role(project_id, user, db)
    item = db.scalar(select(EdgeFunction).where(EdgeFunction.id == function_id, EdgeFunction.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Function not found")
    names = db.scalars(select(FunctionSecret.name).where(FunctionSecret.function_id == item.id).order_by(FunctionSecret.name)).all()
    return {"secrets": names}


@management.get("/{function_id}/invocations")
def invocation_logs(project_id: UUID, function_id: UUID, user: CurrentUser, db: Session = Depends(get_db), limit: int = 100):
    _role(project_id, user, db)
    item = db.scalar(select(EdgeFunction).where(EdgeFunction.id == function_id, EdgeFunction.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Function not found")
    rows = db.scalars(select(FunctionInvocation).where(FunctionInvocation.function_id == item.id).order_by(FunctionInvocation.created_at.desc()).limit(max(1, min(limit, 500)))).all()
    return {"logs": [{
        "id": str(row.id), "status_code": row.status_code, "duration_ms": row.duration_ms,
        "error": row.error, "created_at": row.created_at,
    } for row in rows]}


def _authenticate_key(request: Request, project_id: UUID, db: Session, x_api_key: str | None, authorization: str | None):
    raw = x_api_key
    if not raw and authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
    if not raw or not raw.startswith("cos_live_"):
        raise HTTPException(status_code=401, detail="A valid Cosmic API key is required")
    key = db.scalar(select(ProjectAPIKey).where(ProjectAPIKey.project_id == project_id, ProjectAPIKey.key_hash == hashlib.sha256(raw.encode()).hexdigest()))
    now = datetime.now(timezone.utc)
    if key is None or key.revoked_at is not None or (key.expires_at and key.expires_at <= now):
        raise HTTPException(status_code=401, detail="API key is invalid, revoked, or expired")
    required = "read" if request.method in {"GET", "HEAD"} else "write"
    if required not in key.scopes.split(","):
        raise HTTPException(status_code=403, detail=f"API key does not have {required} scope")
    reset = or_(ProjectAPIKey.window_started_at.is_(None), ProjectAPIKey.window_started_at <= now - timedelta(minutes=1))
    count, maximum = db.execute(update(ProjectAPIKey).where(ProjectAPIKey.id == key.id).values(
        window_started_at=case((reset, now), else_=ProjectAPIKey.window_started_at),
        request_count=case((reset, 1), else_=ProjectAPIKey.request_count + 1),
        last_used_at=now,
    ).returning(ProjectAPIKey.request_count, ProjectAPIKey.rate_limit_per_minute)).one()
    db.commit()
    if count > maximum:
        raise HTTPException(status_code=429, detail="API rate limit exceeded", headers={"Retry-After": "60"})
    return key


async def _run_deno(source: str, request_data: dict[str, Any], env: dict[str, str]):
    deno = os.getenv("COSMIC_DENO_PATH", "deno")
    with tempfile.TemporaryDirectory(prefix="cosmic-function-") as folder:
        root = Path(folder)
        (root / "function.ts").write_text(source, encoding="utf-8")
        runner = r'''
const input = await new Response(Deno.stdin.readable).text();
const data = JSON.parse(input);
const mod = await import("./function.ts");
if (typeof mod.default !== "function") throw new Error("Default export must be a function");
const headers = new Headers(data.headers || {});
const request = new Request("http://function.local/", {
  method: data.method || "POST",
  headers,
  body: ["GET", "HEAD"].includes(data.method) ? undefined : (data.body ?? "")
});
const result = await mod.default(request, { env: data.env || {}, params: {} });
let response;
if (result instanceof Response) response = result;
else response = Response.json(result ?? null);
const body = await response.text();
if (new TextEncoder().encode(body).length > 1048576) throw new Error("Function response exceeds 1 MB");
console.log(JSON.stringify({status: response.status, headers: Object.fromEntries(response.headers.entries()), body}));
'''
        (root / "runner.ts").write_text(runner, encoding="utf-8")
        payload = json.dumps({**request_data, "env": env}, separators=(",", ":")).encode()
        command = [
            deno, "run", "--no-prompt", f"--allow-read={folder}",
            "--deny-net", "--deny-env", "--deny-run", "--deny-write",
            "--deny-ffi", "--deny-sys", "--v8-flags=--max-old-space-size=128",
            str(root / "runner.ts"),
        ]
        process = await asyncio.create_subprocess_exec(
            *command, cwd=folder, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(payload), timeout=MAX_EXECUTION_SECONDS)
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()
            raise TimeoutError("Function execution exceeded 10 seconds")
        if process.returncode != 0:
            message = stderr.decode("utf-8", "replace")[-2000:] or "Function execution failed"
            raise RuntimeError(message)
        if len(stdout) > MAX_OUTPUT_BYTES:
            raise RuntimeError("Function output exceeds 1 MB")
        lines = [line for line in stdout.decode("utf-8", "replace").splitlines() if line.strip()]
        if not lines:
            raise RuntimeError("Function returned no response")
        return json.loads(lines[-1])


@invoke.api_route("/v1/functions/{project_id}/{slug}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def invoke_function(project_id: UUID, slug: str, request: Request, db: Session = Depends(get_db),
                          x_api_key: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    started = time.perf_counter()
    _authenticate_key(request, project_id, db, x_api_key, authorization)
    item = db.scalar(select(EdgeFunction).where(EdgeFunction.project_id == project_id, EdgeFunction.slug == slug, EdgeFunction.enabled.is_(True)))
    if item is None:
        raise HTTPException(status_code=404, detail="Function not found or disabled")
    raw_body = await request.body()
    if len(raw_body) > MAX_INPUT_BYTES:
        raise HTTPException(status_code=413, detail="Function request body exceeds 64 KB")
    secrets_rows = db.scalars(select(FunctionSecret).where(FunctionSecret.function_id == item.id)).all()
    env = {}
    if secrets_rows:
        cipher = _cipher()
        try:
            env = {row.name: cipher.decrypt(row.encrypted_value.encode()).decode() for row in secrets_rows}
        except InvalidToken:
            raise HTTPException(status_code=503, detail="Function secrets could not be decrypted")
    request_data = {
        "method": request.method,
        "headers": {key: value for key, value in request.headers.items() if key.lower() not in {"authorization", "x-api-key", "cookie"}},
        "body": raw_body.decode("utf-8", "replace"),
    }
    status_code, response_headers, response_body, error = 200, {}, "", None
    try:
        result = await _run_deno(item.code, request_data, env)
        status_code = int(result.get("status", 200))
        status_code = status_code if 200 <= status_code <= 599 else 500
        response_headers = result.get("headers", {}) if isinstance(result.get("headers"), dict) else {}
        response_body = result.get("body", "")
        if not isinstance(response_body, str):
            response_body = json.dumps(response_body)
    except TimeoutError as exc:
        status_code, error, response_body = 504, str(exc), json.dumps({"error": str(exc)})
    except Exception as exc:
        status_code, error, response_body = 500, str(exc)[:2000], json.dumps({"error": "Function execution failed"})
    db.add(FunctionInvocation(function_id=item.id, status_code=status_code, duration_ms=max(0, int((time.perf_counter() - started) * 1000)), error=error))
    db.commit()
    safe_headers = {k: v for k, v in response_headers.items() if k.lower() in {"content-type", "cache-control", "access-control-allow-origin"} and isinstance(v, str)}
    return Response(content=response_body, status_code=status_code, headers=safe_headers)
