import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID
from typing import Annotated
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session
from .database import get_db
from .models import User, UserSession, Project, ProjectMember

password_hash = PasswordHash.recommended()
bearer = HTTPBearer(auto_error=False)
ACCESS_MINUTES = int(os.getenv("ACCESS_TOKEN_MINUTES", "15"))
REFRESH_DAYS = int(os.getenv("REFRESH_TOKEN_DAYS", "30"))

def hash_password(password: str) -> str:
    return password_hash.hash(password)

def verify_password(password: str, encoded: str) -> bool:
    try:
        return password_hash.verify(password, encoded)
    except Exception:
        return False

def create_access_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user.id), "iat": now, "jti": secrets.token_urlsafe(16), "exp": now + timedelta(minutes=ACCESS_MINUTES)}, os.environ["JWT_SECRET"], algorithm="HS256")

def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)

def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

def create_session(db: Session, user: User) -> tuple[str, str]:
    refresh = new_refresh_token()
    session = UserSession(user_id=user.id, refresh_token_hash=token_digest(refresh), expires_at=datetime.now(timezone.utc) + timedelta(days=REFRESH_DAYS))
    db.add(session)
    db.commit()
    return create_access_token(user), refresh

def get_current_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)], db: Session = Depends(get_db)) -> User:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = jwt.decode(credentials.credentials, os.environ["JWT_SECRET"], algorithms=["HS256"])
        user_id = payload.get("sub")
    except (jwt.PyJWTError, KeyError):
        raise HTTPException(status_code=401, detail="Invalid or expired access token")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="User account not found")
    return user

CurrentUser = Annotated[User, Depends(get_current_user)]

def require_project_role(project_id, user: User, db: Session, allowed: set[str] | None = None) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.owner_id == user.id:
        role = "Owner"
    else:
        role = db.scalar(select(ProjectMember.role).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user.id))
    if role is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if allowed and role not in allowed:
        raise HTTPException(status_code=403, detail="Insufficient project permissions")
    return project

def require_project_access(request: Request, project_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    allowed = None if request.method in {"GET", "HEAD"} else {"Owner", "Admin", "Developer"}
    return require_project_role(project_id, user, db, allowed)

ProjectAccess = Annotated[Project, Depends(require_project_access)]
