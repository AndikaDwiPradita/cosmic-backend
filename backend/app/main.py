import hmac
import os
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import Base, engine, get_db
from . import models as _models
from .models import Project
from .schemas import ProjectCreate, ProjectRead, ProjectUpdate


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure the initial schema exists even if Railway's pre-deploy migration
    # hook was not executed. create_all is idempotent and preserves existing data.
    Base.metadata.create_all(bind=engine)
    yield
    engine.dispose()


app = FastAPI(
    title="Cosmic Backend API",
    description="Personal Backend-as-a-Service API",
    version="0.2.1",
    lifespan=lifespan,
)

origins = [x.strip() for x in os.getenv("FRONTEND_ORIGINS", "").split(",") if x.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Cosmic-Admin-Token"],
)


def require_admin_token(x_cosmic_admin_token: Annotated[str | None, Header()] = None):
    expected = os.getenv("COSMIC_ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Admin access is not configured on the server")
    if not x_cosmic_admin_token or not hmac.compare_digest(x_cosmic_admin_token, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing admin token")


AdminAccess = Annotated[None, Depends(require_admin_token)]
DbSession = Annotated[Session, Depends(get_db)]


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


@app.get("/api/projects", response_model=list[ProjectRead], dependencies=[Depends(require_admin_token)])
def list_projects(db: DbSession):
    return db.scalars(select(Project).order_by(Project.created_at.desc())).all()


@app.post("/api/projects", response_model=ProjectRead, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin_token)])
def create_project(payload: ProjectCreate, db: DbSession):
    project = Project(name=payload.name, region=payload.region)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


@app.put("/api/projects/{project_id}", response_model=ProjectRead, dependencies=[Depends(require_admin_token)])
def update_project(project_id: UUID, payload: ProjectUpdate, db: DbSession):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    project.name = payload.name
    project.region = payload.region
    db.commit()
    db.refresh(project)
    return project


@app.delete("/api/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_admin_token)])
def delete_project(project_id: UUID, db: DbSession):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    db.delete(project)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
