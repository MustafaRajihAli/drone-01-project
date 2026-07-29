"""Module: drone.api.websocket

Purpose: WebSocket endpoint that pushes live telemetry at 5 Hz to all connected
ground station clients.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import structlog
from fastapi import WebSocket, WebSocketDisconnect

log = structlog.get_logger(__name__)

PUSH_HZ = 5.0


class ConnectionManager:
    """Manages active WebSocket connections."""

    def __init__(self) -> None:
        self._connections: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.append(ws)
        log.info("ws_client_connected", total=len(self._connections))

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self._connections:
            self._connections.remove(ws)
        log.info("ws_client_disconnected", total=len(self._connections))

    async def broadcast(self, message: dict[str, Any]) -> None:
        """Send a JSON message to all connected clients."""
        if not self._connections:
            return

        dead: list[WebSocket] = []
        payload = json.dumps(message, default=str)

        for ws in self._connections:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)

        for ws in dead:
            self.disconnect(ws)

    @property
    def client_count(self) -> int:
        return len(self._connections)


manager = ConnectionManager()


async def telemetry_websocket_endpoint(ws: WebSocket, bridge: Any) -> None:
    """WebSocket handler — pushes telemetry at 5 Hz until client disconnects.

    Add to FastAPI with:
        app.add_api_websocket_route("/ws/telemetry", telemetry_websocket_endpoint)
    """
    await manager.connect(ws)
    try:
        interval = 1.0 / PUSH_HZ
        while True:
            if bridge is not None:
                state = bridge.state
                await ws.send_text(json.dumps({
                    "type": "state",
                    "ts": time.time(),
                    **state.summary(),
                }, default=str))
            await asyncio.sleep(interval)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.warning("ws_error", error=str(e))
    finally:
        manager.disconnect(ws)
