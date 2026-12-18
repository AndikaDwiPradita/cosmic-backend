import asyncio
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import case, or_, select, update

from ..database import SessionLocal, database_url
from ..models import ProjectAPIKey

router = APIRouter(tags=["Realtime"])
CHANNEL_NAME = "cosmic_realtime"
CHANNEL_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")
MAX_MESSAGE_BYTES = 7_500


def validate_channel(value: str) -> str:
    if not CHANNEL_PATTERN.fullmatch(value or ""):
        raise ValueError("Channel must be 1-100 characters: letters, numbers, _, ., :, or -")
    return value


def postgres_async_url() -> str:
    url = database_url()
    if url.startswith("postgresql+psycopg://"):
        return url.replace("postgresql+psycopg://", "postgresql://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql://", 1)
    return url


def authenticate_realtime_key(project_id: UUID, raw_key: str) -> tuple[bool, bool]:
    if not raw_key.startswith("cos_live_"):
        return False, False
    digest = hashlib.sha256(raw_key.encode()).hexdigest()
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        key = db.scalar(
            select(ProjectAPIKey).where(
                ProjectAPIKey.project_id == project_id,
                ProjectAPIKey.key_hash == digest,
                ProjectAPIKey.revoked_at.is_(None),
                or_(ProjectAPIKey.expires_at.is_(None), ProjectAPIKey.expires_at > now),
            )
        )
        if key is None:
            return False, False
        scopes = set(key.scopes.split(","))
        if "read" not in scopes:
            return False, False
        expired_window = or_(
            ProjectAPIKey.window_started_at.is_(None),
            ProjectAPIKey.window_started_at <= now - timedelta(minutes=1),
        )
        result = db.execute(
            update(ProjectAPIKey)
            .where(ProjectAPIKey.id == key.id)
            .values(
                window_started_at=case((expired_window, now), else_=ProjectAPIKey.window_started_at),
                request_count=case((expired_window, 1), else_=ProjectAPIKey.request_count + 1),
                last_used_at=now,
            )
            .returning(ProjectAPIKey.request_count, ProjectAPIKey.rate_limit_per_minute)
        ).one()
        db.commit()
        if result.request_count > result.rate_limit_per_minute:
            return False, False
        return True, "write" in scopes


async def publish(project_id: UUID, channel: str, event: str, payload):
    message = {
        "type": "broadcast",
        "id": str(uuid4()),
        "project_id": str(project_id),
        "channel": channel,
        "event": event,
        "payload": payload,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    encoded = json.dumps(message, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_MESSAGE_BYTES:
        raise ValueError("Realtime message exceeds the 7.5 KB limit")
    async with await psycopg.AsyncConnection.connect(postgres_async_url(), autocommit=True) as conn:
        await conn.execute("SELECT pg_notify(%s, %s)", (CHANNEL_NAME, encoded))


@router.websocket("/v1/realtime/{project_id}")
async def realtime_socket(websocket: WebSocket, project_id: UUID, channel: str = "default"):
    protocols = [part.strip() for part in websocket.headers.get("sec-websocket-protocol", "").split(",")]
    raw_key = next((part for part in protocols if part.startswith("cos_live_")), "")
    if "cosmic-realtime" not in protocols or not raw_key:
        await websocket.close(code=4401, reason="Use the cosmic-realtime subprotocol and a project API key")
        return
    try:
        channel = validate_channel(channel)
    except ValueError:
        await websocket.close(code=4400, reason="Invalid channel")
        return

    authenticated, can_write = authenticate_realtime_key(project_id, raw_key)
    if not authenticated:
        await websocket.close(code=4401, reason="Invalid API key, missing read scope, or rate limit exceeded")
        return

    await websocket.accept(subprotocol="cosmic-realtime")
    await websocket.send_json({"type": "ready", "project_id": str(project_id), "channel": channel})

    async def receive_messages():
        while True:
            raw = await websocket.receive_text()
            if len(raw.encode("utf-8")) > MAX_MESSAGE_BYTES:
                await websocket.send_json({"type": "error", "message": "Message exceeds the 7.5 KB limit"})
                continue
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Message must be valid JSON"})
                continue
            if not isinstance(message, dict) or message.get("type") != "broadcast":
                await websocket.send_json({"type": "error", "message": "Only broadcast messages are supported"})
                continue
            if not can_write:
                await websocket.send_json({"type": "error", "message": "API key requires write scope to broadcast"})
                continue
            event = message.get("event")
            if not isinstance(event, str) or not 1 <= len(event) <= 100:
                await websocket.send_json({"type": "error", "message": "Event must be a string of 1-100 characters"})
                continue
            try:
                await publish(project_id, channel, event, message.get("payload"))
            except ValueError as exc:
                await websocket.send_json({"type": "error", "message": str(exc)})
            except (psycopg.Error, OSError):
                await websocket.send_json({"type": "error", "message": "Realtime message could not be published"})

    async def forward_notifications():
        async with await psycopg.AsyncConnection.connect(postgres_async_url(), autocommit=True) as conn:
            await conn.execute(f"LISTEN {CHANNEL_NAME}")
            async for notification in conn.notifies():
                try:
                    message = json.loads(notification.payload)
                except (TypeError, json.JSONDecodeError):
                    continue
                if message.get("project_id") == str(project_id) and message.get("channel") == channel:
                    await websocket.send_json(message)

    receiver = asyncio.create_task(receive_messages())
    forwarder = asyncio.create_task(forward_notifications())
    try:
        done, pending = await asyncio.wait(
            {receiver, forwarder},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            exception = task.exception()
            if exception:
                raise exception
    except WebSocketDisconnect:
        pass
    except (psycopg.Error, OSError, RuntimeError):
        try:
            await websocket.close(code=1011, reason="Realtime connection failed")
        except RuntimeError:
            pass
    finally:
        for task in (receiver, forwarder):
            if not task.done():
                task.cancel()
        await asyncio.gather(receiver, forwarder, return_exceptions=True)
