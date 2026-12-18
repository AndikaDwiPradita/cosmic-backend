import hashlib
import os
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import case, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import User, UserSession, AuthRateLimit
from ..security import (
    CurrentUser, ACCESS_MINUTES, REFRESH_DAYS, create_session,
    hash_password, token_digest, verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])
COOKIE_NAME = "cosmic_refresh"
RATE_WINDOW = timedelta(minutes=15)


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


class ProfileUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)


class PasswordChangeInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


def enforce_auth_rate_limit(db: Session, request: Request, email: str, action: str):
    now = datetime.now(timezone.utc)
    cutoff = now - RATE_WINDOW
    client_ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")
    checks = [
        (f"{action}:ip:{client_ip[:128]}", 30),
        (f"{action}:email:{email.lower()}", 5),
    ]
    blocked = False
    for raw_key, limit in checks:
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        statement = (
            pg_insert(AuthRateLimit)
            .values(key_hash=key_hash, window_started_at=now, attempts=1)
            .on_conflict_do_update(
                index_elements=[AuthRateLimit.key_hash],
                set_={
                    "attempts": case(
                        (AuthRateLimit.window_started_at <= cutoff, 1),
                        else_=AuthRateLimit.attempts + 1,
                    ),
                    "window_started_at": case(
                        (AuthRateLimit.window_started_at <= cutoff, now),
                        else_=AuthRateLimit.window_started_at,
                    ),
                },
            )
            .returning(AuthRateLimit.attempts)
        )
        attempts = db.execute(statement).scalar_one()
        blocked = blocked or attempts > limit
    # Keep the throttle table bounded without requiring a separate worker.
    db.execute(delete(AuthRateLimit).where(AuthRateLimit.window_started_at < now - timedelta(days=1)))
    db.commit()
    if blocked:
        raise HTTPException(
            status_code=429,
            detail="Too many authentication attempts. Please try again in 15 minutes.",
            headers={"Retry-After": str(int(RATE_WINDOW.total_seconds()))},
        )


def set_refresh_cookie(response: Response, token: str):
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=REFRESH_DAYS * 86400,
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "true").lower() == "true",
        samesite="lax",
        path="/api",
    )


def clear_refresh_cookie(response: Response):
    response.delete_cookie(
        COOKIE_NAME,
        path="/api",
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "true").lower() == "true",
        samesite="lax",
    )


def auth_result(response: Response, user: User, db: Session):
    access, refresh = create_session(db, user)
    set_refresh_cookie(response, refresh)
    return {
        "access_token": access,
        "token_type": "bearer",
        "expires_in": ACCESS_MINUTES * 60,
        "user": {"id": str(user.id), "email": user.email, "display_name": user.display_name},
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterInput, request: Request, response: Response, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    enforce_auth_rate_limit(db, request, email, "register")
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
def login(payload: LoginInput, request: Request, response: Response, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    enforce_auth_rate_limit(db, request, email, "login")
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    return auth_result(response, user, db)


@router.post("/refresh")
def refresh(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Refresh session is missing")
    session = db.scalar(
        select(UserSession)
        .where(
            UserSession.refresh_token_hash == token_digest(token),
            UserSession.revoked_at.is_(None),
        )
        .with_for_update()
    )
    now = datetime.now(timezone.utc)
    if session is None or session.expires_at <= now:
        clear_refresh_cookie(response)
        raise HTTPException(status_code=401, detail="Refresh session is invalid or expired")
    user = db.get(User, session.user_id)
    if user is None:
        clear_refresh_cookie(response)
        raise HTTPException(status_code=401, detail="User account not found")
    session.revoked_at = now
    db.commit()
    return auth_result(response, user, db)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        session = db.scalar(
            select(UserSession).where(
                UserSession.refresh_token_hash == token_digest(token),
                UserSession.revoked_at.is_(None),
            )
        )
        if session:
            session.revoked_at = datetime.now(timezone.utc)
            db.commit()
    clear_refresh_cookie(response)
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=response.headers)


@router.get("/me")
def me(user: CurrentUser):
    return {
        "id": str(user.id),
        "email": user.email,
        "display_name": user.display_name,
        "created_at": user.created_at,
    }


@router.patch("/me")
def update_me(payload: ProfileUpdate, user: CurrentUser, db: Session = Depends(get_db)):
    user.display_name = " ".join(payload.display_name.split())
    if not user.display_name:
        raise HTTPException(status_code=422, detail="Display name is required")
    db.commit()
    return {"id": str(user.id), "email": user.email, "display_name": user.display_name}


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    payload: PasswordChangeInput,
    response: Response,
    user: CurrentUser,
    db: Session = Depends(get_db),
):
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if payload.current_password == payload.new_password:
        raise HTTPException(status_code=422, detail="New password must be different")
    now = datetime.now(timezone.utc)
    user.password_hash = hash_password(payload.new_password)
    user.token_version += 1
    db.execute(
        UserSession.__table__.update()
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.commit()
    clear_refresh_cookie(response)
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=response.headers)
