import asyncio
import json
from collections import defaultdict
from typing import Awaitable, Callable
from uuid import UUID


class NotificationHub:
    """In-memory pub/sub hub for real-time notification pushes.

    Users subscribe with an asyncio.Queue; when a notification is created,
    publish() enqueues a serialized payload to every connected client of that user.
    """

    def __init__(self) -> None:
        self._subscribers: dict[UUID, list[asyncio.Queue]] = defaultdict(list)

    async def subscribe(self, user_id: UUID) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers[user_id].append(q)
        return q

    def unsubscribe(self, user_id: UUID, q: asyncio.Queue) -> None:
        queues = self._subscribers.get(user_id)
        if queues:
            try:
                queues.remove(q)
            except ValueError:
                pass
            if not queues:
                self._subscribers.pop(user_id, None)

    async def publish(self, user_id: UUID, payload: dict) -> None:
        for q in self._subscribers.get(user_id, []):
            q.put_nowait(json.dumps(payload, default=str))


hub = NotificationHub()
