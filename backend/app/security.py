import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request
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
    secret = os.environ.get("JWT_SECRET", "")
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError("JWT_SECRET must contain at least 32 bytes")
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(user.id),
            "iat": now,
            "jti": secrets.token_urlsafe(16),
            "ver": user.token_version,
            "exp": now + timedelta(minutes=ACCESS_MINUTES),
        },
        secret,
        algorithm="HS256",
    )


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User) -> tuple[str, str]:
    refresh = new_refresh_token()
    session = UserSession(
        user_id=user.id,
        refresh_token_hash=token_digest(refresh),
        expires_at=datetime.now(timezone.utc) + timedelta(days=REFRESH_DAYS),
    )
    db.add(session)
    db.commit()
    return create_access_token(user), refresh


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required", headers={"WWW-Authenticate": "Bearer"})
    secret = os.environ.get("JWT_SECRET", "")
    if len(secret.encode("utf-8")) < 32:
        raise HTTPException(status_code=503, detail="Authentication is not configured")
    try:
        payload = jwt.decode(credentials.credentials, secret, algorithms=["HS256"], options={"verify_aud": False})
        token_audience = payload.get("aud")
        if token_audience:
            public_base = os.getenv("COSMIC_PUBLIC_BASE_URL", "https://cosmic-backend-api-production.up.railway.app").rstrip("/")
            mcp_resource = os.getenv("COSMIC_MCP_RESOURCE_URL", public_base + "/mcp/").rstrip("/")
            if token_audience not in {public_base, mcp_resource}:
                raise jwt.InvalidTokenError("Token audience is not valid for Cosmic Backend")
        if payload.get("token_use") == "mcp":
            public_base = os.getenv("COSMIC_PUBLIC_BASE_URL", "https://cosmic-backend-api-production.up.railway.app").rstrip("/")
            if payload.get("iss") != public_base or not token_audience:
                raise jwt.InvalidTokenError("Invalid MCP token issuer or audience")
        user_id = payload.get("sub")
        token_version = payload.get("ver", 0)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired access token")
    user = db.get(User, user_id)
    if user is None or token_version != user.token_version:
        raise HTTPException(status_code=401, detail="Access token is no longer valid")
    request.state.cosmic_user_id = user.id
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_project_role(project_id, user: User, db: Session, allowed: set[str] | None = None) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.owner_id == user.id:
        role = "Owner"
    else:
        role = db.scalar(
            select(ProjectMember.role).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user.id,
            )
        )
    if role is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if allowed and role not in allowed:
        raise HTTPException(status_code=403, detail="Insufficient project permissions")
    return project


def require_project_access(request: Request, project_id: UUID, user: CurrentUser, db: Session = Depends(get_db)):
    allowed = None if request.method in {"GET", "HEAD"} else {"Owner", "Admin", "Developer"}
    return require_project_role(project_id, user, db, allowed)


ProjectAccess = Annotated[Project, Depends(require_project_access)]
