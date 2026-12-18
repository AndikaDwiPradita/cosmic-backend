from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import Project, ProjectMember, User
from ..security import CurrentUser, require_project_role

router = APIRouter(prefix="/api/projects/{project_id}/members", tags=["Project members"])
ROLES = {"Admin", "Developer", "Viewer"}

class MemberCreate(BaseModel):
    email: EmailStr
    role: str = "Viewer"

class MemberUpdate(BaseModel):
    role: str

def manager(project_id: UUID, user: CurrentUser, db: Session):
    return require_project_role(project_id, user, db, {"Owner", "Admin"})

def actor_role(project: Project, user: User, db: Session) -> str:
    if project.owner_id == user.id:
        return "Owner"
    return db.scalar(select(ProjectMember.role).where(ProjectMember.project_id == project.id, ProjectMember.user_id == user.id))

def member_json(member: ProjectMember, db: Session):
    user = db.get(User, member.user_id)
    return {"id": str(member.id), "user_id": str(member.user_id), "email": user.email,
            "display_name": user.display_name, "role": member.role, "created_at": member.created_at if hasattr(member, "created_at") else None}

@router.get("")
def list_members(project_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    project = manager(project_id, user, db)
    owner = db.get(User, project.owner_id)
    rows = db.scalars(select(ProjectMember).where(ProjectMember.project_id == project_id).order_by(ProjectMember.role, ProjectMember.id)).all()
    return {"members": [{"user_id": str(owner.id), "email": owner.email, "display_name": owner.display_name, "role": "Owner", "id": None}] + [member_json(item, db) for item in rows]}

@router.post("", status_code=status.HTTP_201_CREATED)
def add_member(project_id: UUID, payload: MemberCreate, user: CurrentUser, db: Session = Depends(get_db)):
    project = manager(project_id, user, db)
    role = actor_role(project, user, db)
    if payload.role not in ROLES:
        raise HTTPException(status_code=422, detail="Role must be Admin, Developer, or Viewer")
    if role == "Admin" and payload.role == "Admin":
        raise HTTPException(status_code=403, detail="Only the project owner can grant the Admin role")
    target = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if target is None:
        raise HTTPException(status_code=404, detail="No registered user exists with this email")
    if target.id == project.owner_id:
        raise HTTPException(status_code=409, detail="Project owner is already a member")
    existing = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project_id, ProjectMember.user_id == target.id))
    if existing:
        raise HTTPException(status_code=409, detail="User is already a project member")
    member = ProjectMember(project_id=project_id, user_id=target.id, role=payload.role)
    db.add(member)
    db.commit()
    db.refresh(member)
    return member_json(member, db)

@router.patch("/{member_id}")
def update_member(project_id: UUID, member_id: UUID, payload: MemberUpdate, user: CurrentUser, db: Session = Depends(get_db)):
    project = manager(project_id, user, db)
    role = actor_role(project, user, db)
    if payload.role not in ROLES:
        raise HTTPException(status_code=422, detail="Role must be Admin, Developer, or Viewer")
    member = db.scalar(select(ProjectMember).where(ProjectMember.id == member_id, ProjectMember.project_id == project_id))
    if member is None:
        raise HTTPException(status_code=404, detail="Project member not found")
    if role == "Admin" and (member.role == "Admin" or payload.role == "Admin"):
        raise HTTPException(status_code=403, detail="Only the project owner can manage Admin roles")
    member.role = payload.role
    db.commit()
    db.refresh(member)
    return member_json(member, db)

@router.delete("/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(project_id: UUID, member_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    project = manager(project_id, user, db)
    role = actor_role(project, user, db)
    member = db.scalar(select(ProjectMember).where(ProjectMember.id == member_id, ProjectMember.project_id == project_id))
    if member is None:
        raise HTTPException(status_code=404, detail="Project member not found")
    if role == "Admin" and member.role == "Admin":
        raise HTTPException(status_code=403, detail="Only the project owner can remove an Admin")
    db.delete(member)
    db.commit()
    return None
