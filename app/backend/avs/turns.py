"""One heavy program at a time: the order in which automatically approved requests may start."""

from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field

FORGET_AFTER = 15  # seconds; whoever waits asks again at least every two seconds


@dataclass
class Waiter:
    number: int
    kind: str
    task_id: int
    seen: float = field(default_factory=time.monotonic)


class Turns:
    """Those who wait ask again and again, so one that died holds nobody up.

    There are two kinds. A "command" is a shell command that needed approval; it starts only when nothing else runs.
    A "blender" run waits for other Blender runs and for commands of other tasks, but not for a command of its own
    task: that command may be the one that started it, and both would wait forever.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()  # a leaf: nothing else is locked or opened while it is held
        self._numbers = itertools.count()
        self._holders: dict[str, tuple[str, int]] = {}
        self._waiting: dict[str, Waiter] = {}

    def take(self, key: str, kind: str, task_id: int) -> bool:
        """True when `key` may start now. Otherwise it keeps its place in the queue."""
        with self._lock:
            if key in self._holders:
                return True
            now = time.monotonic()
            self._waiting = {k: w for k, w in self._waiting.items() if now - w.seen < FORGET_AFTER}
            me = self._waiting.setdefault(key, Waiter(next(self._numbers), kind, task_id))
            me.seen = now
            # Someone earlier who cannot start yet does not hold back one who can.
            if self._blocked(me) or any(w.number < me.number and not self._blocked(w) for w in self._waiting.values()):
                return False
            del self._waiting[key]
            self._holders[key] = kind, task_id
            return True

    def hold(self, key: str, kind: str, task_id: int) -> None:
        """Something started without waiting, because the user allowed it. Later ones still wait for it."""
        with self._lock:
            self._waiting.pop(key, None)
            self._holders[key] = kind, task_id

    def release(self, key: str) -> None:
        with self._lock:
            self._holders.pop(key, None)
            self._waiting.pop(key, None)

    def release_task(self, task_id: int) -> None:
        with self._lock:
            self._holders = {k: h for k, h in self._holders.items() if h[1] != task_id}
            self._waiting = {k: w for k, w in self._waiting.items() if w.task_id != task_id}

    def active(self, task_id: int) -> bool:
        with self._lock:
            return any(task == task_id for _, task in self._holders.values())

    def _blocked(self, waiter: Waiter) -> bool:
        return any(waiter.kind == "command" or kind == "blender" or task != waiter.task_id for kind, task in self._holders.values())
