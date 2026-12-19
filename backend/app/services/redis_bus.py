from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from app.core.config import settings

try:
    import redis.asyncio as aioredis
except Exception:
    aioredis = None  # type: ignore


class RealtimeBus:
    """WebSocket connection manager + optional Redis Pub/Sub event broadcaster."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._redis: Any = None
        if settings.redis_url and aioredis is not None:
            try:
                self._redis = aioredis.from_url(settings.redis_url, decode_responses=True)
            except Exception:
                self._redis = None

    async def connect(self, user_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._connections[user_id].add(ws)

    def disconnect(self, user_id: str, ws: WebSocket) -> None:
        self._connections[user_id].discard(ws)
        if not self._connections[user_id]:
            self._connections.pop(user_id, None)

    async def publish(self, user_id: str, event_type: str, payload: dict[str, Any]) -> None:
        message = json.dumps({"event": event_type, "data": payload})
        if self._redis is not None:
            try:
                await self._redis.publish(f"user:{user_id}:events", message)
            except Exception:
                pass
        dead: list[WebSocket] = []
        for ws in list(self._connections.get(user_id, ())):
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(user_id, ws)

    def publish_sync(self, user_id: str, event_type: str, payload: dict[str, Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.publish(user_id, event_type, payload))
        except RuntimeError:
            pass


realtime_bus = RealtimeBus()
