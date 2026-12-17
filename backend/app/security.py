import hmac
import os
from typing import Annotated
from fastapi import Header, HTTPException

def require_admin_token(x_cosmic_admin_token: Annotated[str | None, Header()] = None):
    expected = os.getenv("COSMIC_ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Admin access is not configured on the server")
    if not x_cosmic_admin_token or not hmac.compare_digest(x_cosmic_admin_token, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing admin token")
