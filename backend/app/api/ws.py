"""WebSocket endpoint for real-time task events."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()


@router.websocket("/api/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    bus = websocket.app.state.bus
    engine = websocket.app.state.engine
    q = bus.subscribe()
    try:
        await websocket.send_json({"type": "hello", "data": {
            "message": "connected", "active_tasks": engine.active_task_ids()}})
        while True:
            try:
                message = await asyncio.wait_for(q.get(), timeout=20.0)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping", "data": {}})
                continue
            await websocket.send_json(message)
    except (WebSocketDisconnect, RuntimeError, Exception):
        pass
    finally:
        bus.unsubscribe(q)
