import os
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from ..security import CurrentUser

router = APIRouter(prefix="/api/ai", tags=["AI gateway"])

DEFAULT_BASE_URL = "https://9router-production-8dbef2bd.up.railway.app/v1"


def upstream_config() -> tuple[str, str]:
    api_key = os.getenv("9ROUTER_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI provider is not configured on the server",
        )
    base_url = os.getenv("9ROUTER_BASE_URL", DEFAULT_BASE_URL).strip().rstrip("/")
    if not base_url.startswith("https://"):
        raise HTTPException(status_code=500, detail="AI provider URL must use HTTPS")
    return base_url, api_key


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=100_000)


class ChatCompletionInput(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    temperature: float = Field(default=0.7, ge=0, le=2)
    stream: Literal[False] = False


@router.get("/models")
async def list_ai_models(user: CurrentUser):
    base_url, api_key = upstream_config()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0)) as client:
            response = await client.get(
                f"{base_url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Could not reach the AI provider")
    if not response.is_success:
        raise HTTPException(status_code=502, detail="The AI provider could not list models")
    try:
        payload = response.json()
    except ValueError:
        raise HTTPException(status_code=502, detail="The AI provider returned an invalid model list")
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        rows = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise HTTPException(status_code=502, detail="The AI provider returned an invalid model list")
    models = []
    for item in rows:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        model_id = item["id"]
        models.append({"id": model_id, "name": item.get("name") or model_id})
    return {"data": models}


@router.post("/chat/completions")
async def create_chat_completion(payload: ChatCompletionInput, user: CurrentUser):
    base_url, api_key = upstream_config()
    body = {
        "model": payload.model,
        "messages": [message.model_dump() for message in payload.messages],
        "temperature": payload.temperature,
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=8.0)) as client:
            response = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=body,
            )
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="The AI provider timed out")
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Could not reach the AI provider")
    if not response.is_success:
        if response.status_code == 429:
            raise HTTPException(status_code=429, detail="AI provider rate limit reached")
        if response.status_code in (400, 404, 422):
            raise HTTPException(status_code=422, detail="The selected model or request is not supported")
        raise HTTPException(status_code=502, detail="The AI provider could not complete the request")
    try:
        result = response.json()
    except ValueError:
        raise HTTPException(status_code=502, detail="The AI provider returned an invalid response")
    if not isinstance(result, dict) or not isinstance(result.get("choices"), list):
        raise HTTPException(status_code=502, detail="The AI provider returned an invalid chat response")
    return result
