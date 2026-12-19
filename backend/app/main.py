import asyncio
import logging
import os
import time
import traceback
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from .database import Base, engine, get_db, SessionLocal
from . import models as _models
from .models import Project, ProjectMember, APIRequestLog
from .schemas import ProjectCreate, ProjectRead, ProjectUpdate
from .security import CurrentUser, require_project_role
from .routers.database import router as database_router, schema_for
from .routers.sql import router as sql_router
from .routers.auth import router as auth_router
from .routers.members import router as members_router
from .routers.api import management as api_key_router, rest as rest_api_router
from .routers.storage import management as storage_management_router, objects as storage_objects_router
from .routers.realtime import router as realtime_router
from .routers.functions import management as functions_management_router, invoke as functions_invoke_router
from .routers.monitoring import router as monitoring_router
from .routers.oauth import router as oauth_router, RESOURCE as MCP_OAUTH_RESOURCE, ISSUER as OAUTH_ISSUER
from .mcp_server import mcp, mcp_http_app
import hashlib
import jwt
from fastapi.responses import JSONResponse

async def _backup_scheduler():
    """Run a once-daily backup without provisioning another Railway service."""
    lock_id = 731942610
    logger = logging.getLogger("cosmic.backup")
    target_hour = int(os.getenv("COSMIC_BACKUP_UTC_HOUR", "2"))
    logger.info("Daily backup scheduler started; target UTC hour=%s", target_hour)
    print(f"Cosmic backup scheduler task entered; target UTC hour={target_hour}")
    while True:
        try:
            if os.getenv("COSMIC_BACKUP_SCHEDULE_ENABLED", "false").strip().lower() == "true":
                target_hour = int(os.getenv("COSMIC_BACKUP_UTC_HOUR", "2"))
                if not 0 <= target_hour <= 23:
                    raise ValueError("COSMIC_BACKUP_UTC_HOUR must be between 0 and 23")
                from datetime import datetime, timezone
                if datetime.now(timezone.utc).hour >= target_hour:
                    print("Cosmic backup scheduler: checking PostgreSQL advisory lock")
                    with engine.connect() as connection:
                        acquired = connection.execute(
                            text("SELECT pg_try_advisory_lock(:lock_id)"),
                            {"lock_id": lock_id},
                        ).scalar()
                        connection.commit()
                        print(f"Cosmic backup scheduler: advisory lock acquired={bool(acquired)}")
                        if acquired:
                            logger.info("Daily backup lock acquired; starting backup check")
                            try:
                                from .backup_runner import main as run_backup
                                print("Cosmic backup scheduler: invoking backup runner", flush=True)
                                backup_future = asyncio.create_task(asyncio.to_thread(run_backup, False))
                                try:
                                    backup_result = await asyncio.shield(backup_future)
                                    print(f"Cosmic backup scheduler result={backup_result}", flush=True)
                                except asyncio.CancelledError:
                                    await backup_future
                                    raise
                            finally:
                                connection.execute(
                                    text("SELECT pg_advisory_unlock(:lock_id)"),
                                    {"lock_id": lock_id},
                                )
                                connection.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            print(traceback.format_exc(), flush=True)
            logger.exception("Scheduled database backup attempt failed")
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    with SessionLocal() as db:
        projects = db.scalars(select(Project)).all()
        for project in projects:
            db.execute(CreateSchema(schema_for(project.id), if_not_exists=True))
        db.commit()
    backup_task = None
    backup_enabled = os.getenv("COSMIC_BACKUP_SCHEDULE_ENABLED", "false").strip().lower()
    print(f"Cosmic scheduled backups enabled={backup_enabled == 'true'}")
    if backup_enabled == "true":
        backup_task = asyncio.create_task(_backup_scheduler())
    try:
        async with mcp.session_manager.run():
            yield
    finally:
        if backup_task is not None:
            backup_task.cancel()
            try:
                await backup_task
            except asyncio.CancelledError:
                pass
        engine.dispose()

app = FastAPI(
    title="Cosmic Backend API",
    description="Personal Backend-as-a-Service API. Project-scoped REST endpoints use project API keys.",
    version="0.7.0",
    openapi_tags=[
        {"name": "API Keys", "description": "Create, inspect, and revoke project API keys. Secrets are shown only once."},
        {"name": "Auto-generated REST API", "description": "Project-scoped REST data API authenticated with x-api-key."},
    ],
    lifespan=lifespan,
)

origins = [x.strip() for x in os.getenv("FRONTEND_ORIGINS", "").split(",") if x.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key"],
)

allowed_hosts = [x.strip() for x in os.getenv("COSMIC_ALLOWED_HOSTS", "").split(",") if x.strip()]
if allowed_hosts and "*" not in allowed_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-site")
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response

DbSession = Annotated[Session, Depends(get_db)]
app.include_router(auth_router)
app.include_router(members_router)
app.include_router(database_router)
app.include_router(sql_router)
app.include_router(api_key_router)
app.include_router(rest_api_router)
app.include_router(storage_management_router)
app.include_router(storage_objects_router)
app.include_router(realtime_router)
app.include_router(functions_management_router)
app.include_router(functions_invoke_router)
app.include_router(monitoring_router)
app.include_router(oauth_router)
app.mount("/mcp", mcp_http_app)

@app.middleware("http")
async def protect_mcp_with_oauth(request: Request, call_next):
    path = request.scope.get("path", "")
    if path == "/mcp":
        request.scope["path"] = "/mcp/"
        request.scope["raw_path"] = b"/mcp/"
        path = "/mcp/"
    if path == "/mcp/" or path.startswith("/mcp/"):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            return JSONResponse(
                {"error": "unauthorized", "error_description": "OAuth 2.1 login required"},
                status_code=401,
                headers={"WWW-Authenticate": f'Bearer resource_metadata="{OAUTH_ISSUER}/.well-known/oauth-protected-resource"'},
            )
        try:
            secret = os.environ.get("JWT_SECRET", "")
            payload = jwt.decode(auth[7:], secret, algorithms=["HS256"], options={"verify_aud": False})
            if payload.get("aud") != MCP_OAUTH_RESOURCE or payload.get("iss") != OAUTH_ISSUER or payload.get("token_use") != "mcp":
                raise jwt.InvalidTokenError("Wrong OAuth token audience")
        except jwt.PyJWTError:
            return JSONResponse(
                {"error": "invalid_token"},
                status_code=401,
                headers={"WWW-Authenticate": f'Bearer error="invalid_token", resource_metadata="{OAUTH_ISSUER}/.well-known/oauth-protected-resource"'},
            )
    return await call_next(request)


@app.middleware("http")
async def record_api_usage(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    path = request.url.path
    parts = path.split("/")
    project_id = None
    if len(parts) > 3 and ((parts[1] == "v1" and parts[2] in {"projects", "functions"}) or (parts[1] == "api" and parts[2] == "projects")):
        try:
            project_id = UUID(parts[3])
        except ValueError:
            project_id = None
    api_key_id = getattr(request.state, "cosmic_api_key_id", None)
    user_id = getattr(request.state, "cosmic_user_id", None)
    duration_ms = max(0, int((time.perf_counter() - started) * 1000))
    try:
        with SessionLocal() as db:
            if project_id and path.startswith("/v1/"):
                db.add(APIRequestLog(
                    project_id=project_id, api_key_id=api_key_id,
                    method=request.method, path=path[:500],
                    status_code=response.status_code, duration_ms=duration_ms,
                ))
            if request.method not in {"GET", "HEAD", "OPTIONS"} and (path.startswith("/api/projects/") or path.startswith("/v1/")):
                ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "")
                audit_project_id = project_id
                if request.method == "DELETE" and response.status_code == 204 and project_id and path.rstrip("/") == f"/api/projects/{project_id}":
                    # The project row is already gone after the endpoint returns; keep the deletion event as a global audit entry.
                    audit_project_id = None
                db.add(_models.AuditLog(
                    project_id=audit_project_id, user_id=user_id, api_key_id=api_key_id,
                    actor_type="user" if user_id else ("api_key" if api_key_id else "anonymous"),
                    action=request.method, resource="/".join(parts[4:6])[:120] or "project",
                    path=path[:500], status_code=response.status_code,
                    ip_hash=hashlib.sha256(ip.encode()).hexdigest() if ip else None,
                ))
            db.commit()
    except (ValueError, SQLAlchemyError):
        pass
    return response

@app.get("/")
def root():
    return {"name": "Cosmic Backend", "status": "running", "version": app.version, "docs": "/docs"}

@app.get("/health")
def health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected", "service": "cosmic-backend-api", "version": app.version}
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Database is unavailable")

@app.get("/api/projects", response_model=list[ProjectRead])
def list_projects(user: CurrentUser, db: DbSession):
    member_ids = select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
    return db.scalars(select(Project).where((Project.owner_id == user.id) | Project.id.in_(member_ids)).order_by(Project.created_at.desc())).all()

@app.post("/api/projects", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, user: CurrentUser, db: DbSession):
    project = Project(owner_id=user.id, name=payload.name, region=payload.region)
    try:
        db.add(project)
        db.flush()
        db.execute(CreateSchema(schema_for(project.id), if_not_exists=True))
        db.commit()
        db.refresh(project)
        return project
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not provision project database schema")

@app.put("/api/projects/{project_id}", response_model=ProjectRead)
def update_project(project_id: UUID, payload: ProjectUpdate, user: CurrentUser, db: DbSession):
    project = require_project_role(project_id, user, db, {"Owner", "Admin"})
    project.name = payload.name
    project.region = payload.region
    db.commit()
    db.refresh(project)
    return project

@app.delete("/api/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: UUID, user: CurrentUser, db: DbSession):
    project = require_project_role(project_id, user, db, {"Owner"})
    try:
        db.execute(DropSchema(schema_for(project.id), cascade=True, if_exists=True))
        db.delete(project)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not delete project and its database schema")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
