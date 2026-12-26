"""In-process publish/subscribe used by the Server-Sent Events endpoint."""

from __future__ import annotations

import asyncio
import threading
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._subscribers: dict[asyncio.Queue, asyncio.AbstractEventLoop] = {}
        self._lock = threading.Lock()
        self.closed = False

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        with self._lock:
            self._subscribers[queue] = asyncio.get_running_loop()
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.pop(queue, None)

    @property
    def listeners(self) -> int:
        return len(self._subscribers)

    def publish(self, kind: str, **data: Any) -> None:
        """Safe to call from any thread."""
        with self._lock:
            targets = list(self._subscribers.items())
        for queue, loop in targets:
            try:
                loop.call_soon_threadsafe(self._put, queue, {"type": kind, **data})
            except RuntimeError:  # that loop is closing
                self.unsubscribe(queue)

    def close(self) -> None:
        self.closed = True
        self.publish("shutdown")

    @staticmethod
    def _put(queue: asyncio.Queue, event: dict) -> None:
        if queue.full():  # a stuck browser tab: tell it to reload everything instead
            while not queue.empty():
                queue.get_nowait()
            event = {"type": "resync"}
        queue.put_nowait(event)
