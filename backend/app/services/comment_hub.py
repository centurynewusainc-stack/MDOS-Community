import asyncio
import json
from collections import defaultdict
from typing import Any
from uuid import UUID


class CommentHub:
    """In-memory pub/sub hub for real-time comment events per document."""

    def __init__(self) -> None:
        self._subscribers: dict[UUID, list[asyncio.Queue]] = defaultdict(list)

    async def subscribe(self, doc_id: UUID) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers[doc_id].append(q)
        return q

    def unsubscribe(self, doc_id: UUID, q: asyncio.Queue) -> None:
        queues = self._subscribers.get(doc_id)
        if queues:
            try:
                queues.remove(q)
            except ValueError:
                pass
            if not queues:
                self._subscribers.pop(doc_id, None)

    async def publish(self, doc_id: UUID, event: dict[str, Any]) -> None:
        for q in self._subscribers.get(doc_id, []):
            q.put_nowait(json.dumps(event, default=str))


comment_hub = CommentHub()
