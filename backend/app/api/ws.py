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

    async def disconnected():
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass

    watcher = asyncio.create_task(disconnected())
    pending = asyncio.create_task(q.get())
    try:
        await websocket.send_json({"type": "hello", "data": {
            "message": "connected", "active_tasks": engine.active_task_ids()}})
        while True:
            done, _ = await asyncio.wait((watcher, pending), timeout=20, return_when=asyncio.FIRST_COMPLETED)
            if watcher in done:
                break
            if pending in done:
                await websocket.send_json(pending.result())
                pending = asyncio.create_task(q.get())
            else:
                await websocket.send_json({"type": "ping", "data": {}})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bus.unsubscribe(q)
        watcher.cancel()
        pending.cancel()
        await asyncio.gather(watcher, pending, return_exceptions=True)
