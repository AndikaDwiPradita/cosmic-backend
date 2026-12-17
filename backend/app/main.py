import os
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from .database import Base, engine, get_db, SessionLocal
from . import models as _models
from .models import Project
from .schemas import ProjectCreate, ProjectRead, ProjectUpdate
from .security import require_admin_token
from .routers.database import router as database_router, schema_for
from .routers.sql import router as sql_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    # Backfill a private schema for every existing project without touching public data.
    with SessionLocal() as db:
        projects = db.scalars(select(Project)).all()
        for project in projects:
            db.execute(CreateSchema(schema_for(project.id), if_not_exists=True))
        db.commit()
    yield
    engine.dispose()

app = FastAPI(
    title="Cosmic Backend API",
    description="Personal Backend-as-a-Service API",
    version="0.3.0",
    lifespan=lifespan,
)

origins = [x.strip() for x in os.getenv("FRONTEND_ORIGINS", "").split(",") if x.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Cosmic-Admin-Token"],
)

AdminAccess = Annotated[None, Depends(require_admin_token)]
DbSession = Annotated[Session, Depends(get_db)]

app.include_router(database_router)
app.include_router(sql_router)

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
    try:
        db.execute(DropSchema(schema_for(project.id), cascade=True, if_exists=True))
        db.delete(project)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=500, detail="Could not delete project and its database schema")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
