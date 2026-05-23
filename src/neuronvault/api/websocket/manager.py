"""
NeuronVault — WebSocket Connection Manager
===========================================
Manages active WebSocket connections and broadcasts domain events to clients.

Design:
- ConnectionManager holds a set of active WebSocket connections.
- Connections are identified by a connection_id (UUID) for selective
  targeting in the future.
- broadcast() fans out to all connections; failed sends are pruned silently.
- The event bus publishes to the manager via an event handler, so the
  API layer and event bus remain decoupled.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from neuronvault.core.logging import get_logger
from neuronvault.domain.events.base import DomainEvent

logger = get_logger(__name__)


class WebSocketConnectionManager:
    """Registry of active WebSocket connections with broadcast support."""

    def __init__(self) -> None:
        # connection_id → WebSocket
        self._connections: dict[str, WebSocket] = {}
        # topic → set of connection_ids (for topic-filtered subscriptions)
        self._subscriptions: dict[str, set[str]] = defaultdict(set)

    async def connect(self, websocket: WebSocket) -> str:
        """Accept and register a new WebSocket connection.

        Returns the assigned connection_id.
        """
        await websocket.accept()
        connection_id = str(uuid.uuid4())
        self._connections[connection_id] = websocket
        logger.info(
            "websocket.connected",
            connection_id=connection_id,
            total=len(self._connections),
        )
        return connection_id

    async def disconnect(self, connection_id: str) -> None:
        """Remove a connection from the registry."""
        self._connections.pop(connection_id, None)
        # Remove from all topic subscriptions
        for subscribers in self._subscriptions.values():
            subscribers.discard(connection_id)
        logger.info(
            "websocket.disconnected",
            connection_id=connection_id,
            total=len(self._connections),
        )

    def subscribe_to_topic(self, connection_id: str, topic: str) -> None:
        """Subscribe a connection to a specific event topic."""
        self._subscriptions[topic].add(connection_id)

    def unsubscribe_from_topic(self, connection_id: str, topic: str) -> None:
        """Remove a connection from a specific event topic."""
        subscribers = self._subscriptions.get(topic)
        if subscribers is None:
            return
        subscribers.discard(connection_id)
        if not subscribers:
            self._subscriptions.pop(topic, None)

    async def send_to(self, connection_id: str, data: dict[str, Any]) -> bool:
        """Send a message to a specific connection. Returns False if gone."""
        ws = self._connections.get(connection_id)
        if ws is None:
            return False
        try:
            await ws.send_json(data)
            return True
        except Exception as exc:
            logger.warning(
                "websocket.send_failed",
                connection_id=connection_id,
                error=str(exc),
            )
            await self.disconnect(connection_id)
            return False

    async def broadcast(self, data: dict[str, Any]) -> int:
        """Broadcast to all connected clients. Returns number of successful sends."""
        if not self._connections:
            return 0
        disconnected: list[str] = []
        sent = 0
        for connection_id, ws in list(self._connections.items()):
            try:
                await ws.send_json(data)
                sent += 1
            except Exception:
                disconnected.append(connection_id)
        for cid in disconnected:
            await self.disconnect(cid)
        return sent

    async def broadcast_event(self, event: DomainEvent) -> int:
        """Broadcast a domain event to all subscribed clients."""
        payload = {
            "type": "event",
            "topic": event.event_topic,
            "event_id": event.event_id,
            "occurred_at": event.occurred_at.isoformat(),
            "payload": event.model_dump(
                mode="json",
                exclude={"event_id", "occurred_at", "schema_version"},
            ),
        }
        targets = self._resolve_event_targets(event.event_topic)
        if not targets:
            return await self.broadcast(payload)

        sent = 0
        for connection_id in list(targets):
            if await self.send_to(connection_id, payload):
                sent += 1
        return sent

    async def send_error(self, connection_id: str, code: str, message: str) -> None:
        """Send a structured error message to a specific connection."""
        await self.send_to(connection_id, {
            "type": "error",
            "code": code,
            "message": message,
        })

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    def _resolve_event_targets(self, topic: str) -> set[str]:
        targets: set[str] = set()
        for subscribed_topic, connection_ids in self._subscriptions.items():
            if self._topic_matches(subscribed_topic, topic):
                targets.update(connection_ids)
        return targets

    @staticmethod
    def _topic_matches(subscription: str, topic: str) -> bool:
        if subscription == topic:
            return True
        if subscription.endswith(".*"):
            return topic.startswith(subscription[:-2])
        return False
