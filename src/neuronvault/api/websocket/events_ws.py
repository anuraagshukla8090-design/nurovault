"""
NeuronVault — WebSocket Events Endpoint
=========================================
Real-time event stream for connected clients.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from neuronvault.api.websocket.manager import WebSocketConnectionManager
from neuronvault.core.logging import bind_correlation_id, get_logger

router = APIRouter(tags=["websocket"])
logger = get_logger(__name__)


async def events_websocket(
    websocket: WebSocket,
    manager: WebSocketConnectionManager,
) -> None:
    """Handle a WebSocket connection for the event stream.

    The client connects and receives a stream of domain events in real-time.
    The connection stays open until the client disconnects or the server shuts down.

    Message format sent to client:
        {
            "type": "event",
            "topic": "file.created",
            "event_id": "...",
            "occurred_at": "...",
            "payload": { ... }
        }

    Client can send:
        { "action": "ping" }       → receives { "type": "pong" }
        { "action": "subscribe", "topic": "file.*" }  → topic filter
    """
    cid = bind_correlation_id()
    connection_id = await manager.connect(websocket)

    try:
        # Send initial connection acknowledgement
        await websocket.send_json({
            "type": "connected",
            "connection_id": connection_id,
            "correlation_id": cid,
            "message": "Connected to NeuronVault event stream.",
        })

        # Keep connection alive — listen for client messages
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_json(), timeout=30.0)
            except asyncio.TimeoutError:
                # Send keepalive ping
                await websocket.send_json({"type": "ping"})
                continue

            action = data.get("action", "")

            if action == "ping":
                await websocket.send_json({"type": "pong"})

            elif action == "subscribe":
                topic = data.get("topic", "")
                if topic:
                    manager.subscribe_to_topic(connection_id, topic)
                    await websocket.send_json({
                        "type": "subscribed",
                        "topic": topic,
                    })

            elif action == "unsubscribe":
                topic = data.get("topic", "")
                if topic:
                    manager.unsubscribe_from_topic(connection_id, topic)
                    await websocket.send_json({
                        "type": "unsubscribed",
                        "topic": topic,
                    })

    except WebSocketDisconnect:
        logger.info("websocket.client_disconnected", connection_id=connection_id)
    except Exception as exc:
        logger.error(
            "websocket.error",
            connection_id=connection_id,
            error=str(exc),
            exc_info=True,
        )
    finally:
        await manager.disconnect(connection_id)
