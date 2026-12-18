import os
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import User, UserSession
from ..security import (CurrentUser, ACCESS_MINUTES, REFRESH_DAYS, create_access_token,
    create_session, hash_password, token_digest, verify_password)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])
COOKIE_NAME = "cosmic_refresh"

class RegisterInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=80)
    @field_validator("display_name")
    @classmethod
    def clean_name(cls, value):
        value = " ".join(value.split())
        if not value:
            raise ValueError("Display name is required")
        return value

class LoginInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

def set_refresh_cookie(response: Response, token: str):
    response.set_cookie(COOKIE_NAME, token, max_age=REFRESH_DAYS * 86400, httponly=True,
        secure=os.getenv("COOKIE_SECURE", "true").lower() == "true", samesite="lax", path="/api/auth")

def auth_result(response: Response, user: User, db: Session):
    access, refresh = create_session(db, user)
    set_refresh_cookie(response, refresh)
    return {"access_token": access, "token_type": "bearer", "expires_in": ACCESS_MINUTES * 60,
            "user": {"id": str(user.id), "email": user.email, "display_name": user.display_name}}

@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterInput, response: Response, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    user = User(email=email, password_hash=hash_password(payload.password), display_name=payload.display_name)
    db.add(user)
    try:
        db.commit()
        db.refresh(user)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=409, detail="Could not create account")
    return auth_result(response, user, db)

@router.post("/login")
def login(payload: LoginInput, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    return auth_result(response, user, db)

@router.post("/refresh")
def refresh(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Refresh session is missing")
    session = db.scalar(select(UserSession).where(UserSession.refresh_token_hash == token_digest(token), UserSession.revoked_at.is_(None)))
    now = datetime.now(timezone.utc)
    if session is None or session.expires_at <= now:
        raise HTTPException(status_code=401, detail="Refresh session is invalid or expired")
    user = db.get(User, session.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="User account not found")
    session.revoked_at = now
    db.commit()
    return auth_result(response, user, db)

@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        session = db.scalar(select(UserSession).where(UserSession.refresh_token_hash == token_digest(token), UserSession.revoked_at.is_(None)))
        if session:
            session.revoked_at = datetime.now(timezone.utc)
            db.commit()
    response.delete_cookie(COOKIE_NAME, path="/api/auth", httponly=True, secure=os.getenv("COOKIE_SECURE", "true").lower() == "true", samesite="lax")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response

@router.get("/me")
def me(user: CurrentUser):
    return {"id": str(user.id), "email": user.email, "display_name": user.display_name, "created_at": user.created_at}

class ProfileUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)

@router.patch("/me")
def update_me(payload: ProfileUpdate, user: CurrentUser, db: Session = Depends(get_db)):
    user.display_name = " ".join(payload.display_name.split())
    if not user.display_name:
        raise HTTPException(status_code=422, detail="Display name is required")
    db.commit()
    return {"id": str(user.id), "email": user.email, "display_name": user.display_name}
