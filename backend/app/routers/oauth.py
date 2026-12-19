"""OAuth 2.1 authorization server for Cosmic Backend MCP clients."""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from uuid import uuid4

import jwt
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import User, OAuthClient, OAuthAuthorizationCode, OAuthRefreshToken
from ..security import ACCESS_MINUTES, REFRESH_DAYS, verify_password, token_digest
from .auth import enforce_auth_rate_limit

router = APIRouter(tags=["MCP OAuth 2.1"])
PUBLIC_BASE = os.getenv("COSMIC_PUBLIC_BASE_URL", "https://cosmic-backend-api-production.up.railway.app").rstrip("/")
RESOURCE = os.getenv("COSMIC_MCP_RESOURCE_URL", PUBLIC_BASE + "/mcp/")
ISSUER = PUBLIC_BASE
AUTH_CODE_TTL = 300


def _now():
    return datetime.now(timezone.utc)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _valid_redirect(uri: str) -> bool:
    from urllib.parse import urlparse
    parsed = urlparse(uri)
    return (not parsed.fragment and not parsed.username and not parsed.password) and ((parsed.scheme == "https" and bool(parsed.netloc)) or (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ))


def _client(db: Session, client_id: str) -> OAuthClient:
    client = db.get(OAuthClient, client_id)
    if client is None:
        raise HTTPException(400, "Unknown OAuth client_id")
    return client


@router.get("/.well-known/oauth-protected-resource")
def protected_resource_metadata():
    return {
        "resource": RESOURCE,
        "authorization_servers": [ISSUER],
        "bearer_methods_supported": ["header"],
        "scopes_supported": ["cosmic"],
    }


@router.get("/.well-known/oauth-authorization-server")
def authorization_server_metadata():
    return {
        "issuer": ISSUER,
        "authorization_endpoint": PUBLIC_BASE + "/oauth/authorize",
        "token_endpoint": PUBLIC_BASE + "/oauth/token",
        "registration_endpoint": PUBLIC_BASE + "/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": ["cosmic"],
    }


@router.post("/oauth/register")
async def register_client(request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Expected JSON client metadata")
    redirects = body.get("redirect_uris")
    if not isinstance(redirects, list) or not redirects or len(redirects) > 10:
        raise HTTPException(400, "redirect_uris must contain 1 to 10 URLs")
    if not all(isinstance(uri, str) and _valid_redirect(uri) for uri in redirects):
        raise HTTPException(400, "Redirect URIs must use HTTPS or localhost")
    if body.get("token_endpoint_auth_method", "none") != "none":
        raise HTTPException(400, "Only public clients with token_endpoint_auth_method=none are supported")
    grants = body.get("grant_types", ["authorization_code", "refresh_token"])
    responses = body.get("response_types", ["code"])
    if set(grants) - {"authorization_code", "refresh_token"} or set(responses) != {"code"}:
        raise HTTPException(400, "Only authorization_code and refresh_token with code are supported")
    client_id = str(uuid4())
    client = OAuthClient(
        client_id=client_id,
        client_name=str(body.get("client_name") or "MCP Client")[:120],
        redirect_uris=json.dumps(redirects),
    )
    db.add(client)
    db.commit()
    return JSONResponse({
        "client_id": client_id,
        "client_name": client.client_name,
        "redirect_uris": redirects,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }, status_code=201)


@router.get("/oauth/authorize", response_class=HTMLResponse)
def authorize(
    request: Request,
    response: Response,
    client_id: str,
    redirect_uri: str,
    response_type: str,
    code_challenge: str,
    code_challenge_method: str,
    state: str,
    resource: str,
    scope: str = "cosmic",
    db: Session = Depends(get_db),
):
    client = _client(db, client_id)
    if response_type != "code" or redirect_uri not in json.loads(client.redirect_uris):
        raise HTTPException(400, "Invalid response_type or redirect_uri")
    if not _valid_redirect(redirect_uri):
        raise HTTPException(400, "Redirect URI must use HTTPS or localhost")
    if code_challenge_method != "S256" or len(code_challenge) < 43 or len(code_challenge) > 128:
        raise HTTPException(400, "PKCE S256 is required")
    if resource.rstrip("/") + "/" != RESOURCE.rstrip("/") + "/":
        raise HTTPException(400, "Invalid resource parameter")
    if not state or len(state) > 512:
        raise HTTPException(400, "A valid state parameter is required")
    csrf = secrets.token_urlsafe(24)
    params = {
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": response_type,
        "code_challenge": code_challenge, "code_challenge_method": code_challenge_method,
        "state": state, "resource": resource, "scope": scope,
    }
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">'
        for k, v in params.items()
    )
    page = f"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Authorize Cosmic Backend</title><style>
    body{{font:16px system-ui;background:#101114;color:#f5f5f5;display:grid;place-items:center;min-height:100vh;margin:0}}
    main{{width:min(390px,calc(100% - 40px));padding:28px;border:1px solid #333;border-radius:18px;background:#191a1f}}
    input{{box-sizing:border-box;width:100%;padding:13px;margin:8px 0 14px;border:1px solid #444;border-radius:9px;background:#101114;color:white}}
    button{{width:100%;padding:13px;border:0;border-radius:9px;background:#eee;color:#111;font-weight:700}}
    small{{color:#aaa}}</style></head><body><main><h2>Login Cosmic Backend</h2>
    <p>Masuk untuk mengizinkan <b>{html.escape(client.client_name)}</b> mengakses Cosmic Backend melalui MCP.</p>
    <form method="post" action="/oauth/authorize/complete">{hidden}
    <input type="hidden" name="csrf" value="{csrf}">
    <label>Email</label><input name="email" type="email" autocomplete="username" required>
    <label>Password</label><input name="password" type="password" autocomplete="current-password" required>
    <button type="submit">Login & Izinkan MCP</button></form>
    <small>Akses mengikuti izin akun dan role project kamu.</small></main></body></html>"""
    result = HTMLResponse(page)
    result.set_cookie("oauth_login_csrf", csrf, max_age=600, httponly=True, secure=True, samesite="lax", path="/oauth")
    return result


@router.post("/oauth/authorize/complete")
def complete_authorize(
    request: Request,
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    response_type: str = Form(...),
    code_challenge: str = Form(...),
    code_challenge_method: str = Form(...),
    state: str = Form(...),
    resource: str = Form(...),
    scope: str = Form("cosmic"),
    csrf: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    if not secrets.compare_digest(csrf, request.cookies.get("oauth_login_csrf", "")):
        raise HTTPException(400, "OAuth login session expired. Restart authorization.")
    client = _client(db, client_id)
    if redirect_uri not in json.loads(client.redirect_uris) or response_type != "code":
        raise HTTPException(400, "Invalid OAuth client or redirect URI")
    if resource.rstrip("/") + "/" != RESOURCE.rstrip("/") + "/" or code_challenge_method != "S256":
        raise HTTPException(400, "Invalid OAuth resource or PKCE parameters")
    normalized_email = email.lower().strip()
    enforce_auth_rate_limit(db, request, normalized_email, "oauth_login")
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not verify_password(password, user.password_hash):
        raise HTTPException(401, "Email or password is incorrect")
    raw_code = secrets.token_urlsafe(40)
    db.add(OAuthAuthorizationCode(
        code_hash=token_digest(raw_code), client_id=client_id, user_id=user.id,
        redirect_uri=redirect_uri, code_challenge=code_challenge, resource=RESOURCE,
        expires_at=_now() + timedelta(seconds=AUTH_CODE_TTL),
    ))
    db.commit()
    target = redirect_uri + ("&" if "?" in redirect_uri else "?") + urlencode({"code": raw_code, "state": state})
    result = RedirectResponse(target, status_code=303)
    result.delete_cookie("oauth_login_csrf", path="/oauth")
    return result


@router.post("/oauth/token")
def token(
    grant_type: str = Form(...),
    client_id: str = Form(...),
    code: str | None = Form(None),
    redirect_uri: str | None = Form(None),
    code_verifier: str | None = Form(None),
    refresh_token: str | None = Form(None),
    resource: str = Form(...),
    db: Session = Depends(get_db),
):
    client = _client(db, client_id)
    if resource.rstrip("/") + "/" != RESOURCE.rstrip("/") + "/":
        raise HTTPException(400, "Invalid resource parameter")
    now = _now()
    if grant_type == "authorization_code":
        if not code or not redirect_uri or not code_verifier or len(code_verifier) < 43 or len(code_verifier) > 128:
            raise HTTPException(400, "Missing authorization code or PKCE verifier")
        auth_code = db.scalar(select(OAuthAuthorizationCode).where(
            OAuthAuthorizationCode.code_hash == token_digest(code),
            OAuthAuthorizationCode.client_id == client_id,
            OAuthAuthorizationCode.used_at.is_(None),
        ).with_for_update())
        if auth_code is None or auth_code.expires_at <= now or auth_code.redirect_uri != redirect_uri or auth_code.resource != RESOURCE:
            raise HTTPException(400, "Authorization code is invalid or expired")
        challenge = _b64(hashlib.sha256(code_verifier.encode()).digest())
        if not secrets.compare_digest(challenge, auth_code.code_challenge):
            raise HTTPException(400, "PKCE verification failed")
        user_id = auth_code.user_id
        auth_code.used_at = now
        db.flush()
    elif grant_type == "refresh_token":
        if not refresh_token:
            raise HTTPException(400, "refresh_token is required")
        old = db.scalar(select(OAuthRefreshToken).where(
            OAuthRefreshToken.token_hash == token_digest(refresh_token),
            OAuthRefreshToken.client_id == client_id,
            OAuthRefreshToken.revoked_at.is_(None),
        ).with_for_update())
        if old is None or old.expires_at <= now or old.resource != RESOURCE:
            raise HTTPException(400, "Refresh token is invalid or expired")
        user_id = old.user_id
        old.revoked_at = now
        db.flush()
    else:
        raise HTTPException(400, "Unsupported grant_type")

    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(400, "User account no longer exists")
    secret = os.environ.get("JWT_SECRET", "")
    if len(secret.encode()) < 32:
        raise HTTPException(503, "OAuth signing is not configured")
    access = jwt.encode({
        "sub": str(user.id), "iat": now, "jti": secrets.token_urlsafe(16),
        "ver": user.token_version, "exp": now + timedelta(minutes=ACCESS_MINUTES),
        "iss": ISSUER, "aud": RESOURCE, "token_use": "mcp",
        "scope": "cosmic",
    }, secret, algorithm="HS256")
    raw_refresh = secrets.token_urlsafe(48)
    db.add(OAuthRefreshToken(
        token_hash=token_digest(raw_refresh), client_id=client_id, user_id=user.id,
        resource=RESOURCE, expires_at=now + timedelta(days=REFRESH_DAYS),
    ))
    db.commit()
    return {
        "access_token": access, "token_type": "Bearer",
        "expires_in": ACCESS_MINUTES * 60, "refresh_token": raw_refresh,
        "refresh_token_expires_in": REFRESH_DAYS * 86400, "scope": "cosmic",
    }


@router.post("/oauth/revoke")
def revoke_token(
    token: str = Form(...),
    token_type_hint: str | None = Form(None),
    client_id: str = Form(...),
    db: Session = Depends(get_db),
):
    _client(db, client_id)
    item = db.scalar(select(OAuthRefreshToken).where(
        OAuthRefreshToken.token_hash == token_digest(token),
        OAuthRefreshToken.client_id == client_id,
    ))
    if item and item.revoked_at is None:
        item.revoked_at = _now()
        db.commit()
    return Response(status_code=200)
