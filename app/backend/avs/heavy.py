"""Tells when a task uses the processor or the graphics card heavily, and since when.

The processor is measured: the time used by the Claude process of a task and everything it started. The graphics card
cannot be measured per program, so the programs that use it (Blender and ComfyUI, both started by the app) report
themselves while they run.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .activity import record
from .db import Database
from .events import EventBus
from .models import now
from .runner import Runner, Running, cpus_for

log = logging.getLogger("avs.heavy")
INTERVAL = 2
SHARE = 0.6  # of the cores that tasks may use
BEGINS_AFTER, ENDS_AFTER = 3, 5  # measurements in a row, so that a short peak or pause changes nothing
TICKS = os.sysconf("SC_CLK_TCK")
NAMES = {"cpu": "processor", "gpu": "graphics card"}


@dataclass
class Item:
    run: Running
    kind: str  # cpu | gpu
    program: str
    since: datetime
    cores: float | None = None


@dataclass
class Usage:
    """What is remembered about one task between two measurements."""

    run: Running
    at: float
    total: int
    single: dict[int, int]
    high: int = 0
    low: int = 0
    since: datetime = field(default_factory=now)


def processes() -> dict[int, tuple[int, str, int, int]]:
    """pid -> (parent, name, own processor time, the same with that of ended children)"""
    found = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            head, _, tail = Path(f"/proc/{pid}/stat").read_text().rpartition(")")
        except OSError:
            continue
        facts = tail.split()
        own = int(facts[11]) + int(facts[12])
        found[int(pid)] = int(facts[1]), head.partition("(")[2], own, own + int(facts[13]) + int(facts[14])
    return found


def below(root: int, table: dict[int, tuple]) -> list[int]:
    children: dict[int, list[int]] = {}
    for pid, facts in table.items():
        children.setdefault(facts[0], []).append(pid)
    found, todo = [], [root] if root in table else []
    while todo:
        found.append(pid := todo.pop())
        todo += children.get(pid, [])
    return found


class HeavyWork:
    def __init__(self, runner: Runner, db: Database, bus: EventBus) -> None:
        self.runner, self.db, self.bus = runner, db, bus
        self.interval: float = INTERVAL
        self._items: dict[object, Item] = {}
        self._usage: dict[int, Usage] = {}
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="heavy", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._thread:
            self._thread.join(timeout=10)

    def view(self) -> list[Item]:
        return sorted(list(self._items.values()), key=lambda i: i.since)

    @contextmanager
    def program(self, run: Running, program: str) -> Iterator[None]:
        """Around a program that works on the graphics card."""
        key = object()
        self._begin(key, Item(run, "gpu", program, now()))
        try:
            yield
        finally:
            self._finish(key)

    # ---- measuring ----

    def _loop(self) -> None:
        while not self._stopping.wait(self.interval):
            try:
                self._measure()
            except Exception:  # a warning that fails must not end all later ones
                log.exception("could not measure the processor use of the tasks")

    def _measure(self) -> None:
        runs = {r.task_id: r for r in list(self.runner.running.values()) if r.process}
        for task_id, usage in list(self._usage.items()):
            if runs.get(task_id) is not usage.run:
                del self._usage[task_id]
                self._finish(("cpu", task_id))
        if not runs:
            return
        limit = SHARE * len(cpus_for(self.runner.preferences().cpu_percent))
        table, moment = processes(), time.monotonic()
        for task_id, run in runs.items():
            pids = below(run.process.pid, table)
            single, total = {p: table[p][2] for p in pids}, sum(table[p][3] for p in pids)
            last = self._usage.get(task_id)
            if last is None:
                self._usage[task_id] = Usage(run, moment, total, single)
                continue
            cores = max(0, total - last.total) / TICKS / (moment - last.at)
            busiest = max(pids, key=lambda p: single[p] - last.single.get(p, 0), default=None)
            last.at, last.total, last.single = moment, total, single
            if cores >= limit:
                last.high, last.low = last.high + 1, 0
                if last.high == 1:
                    last.since = now() - timedelta(seconds=self.interval)
            else:
                last.high, last.low = 0, last.low + 1
            key = "cpu", task_id
            if item := self._items.get(key):
                item.cores = cores
                if last.low >= ENDS_AFTER:
                    self._finish(key)
            elif last.high >= BEGINS_AFTER:
                self._begin(key, Item(run, "cpu", table[busiest][1], last.since, cores))

    # ---- telling ----

    def _begin(self, key: object, item: Item) -> None:
        self._items[key] = item
        self._tell(item, f"Heavy use of the {NAMES[item.kind]} began: {item.program}", "warning")

    def _finish(self, key: object) -> None:
        if item := self._items.pop(key, None):
            seconds = round((now() - item.since).total_seconds())
            self._tell(item, f"Heavy use of the {NAMES[item.kind]} ended after {seconds // 60}:{seconds % 60:02d}", "phase")

    def _tell(self, item: Item, text: str, kind: str) -> None:
        try:
            self.runner.note(item.run, kind, text)
            with self.db.write() as session:
                record(session, "task", f"Task {item.run.task_id}: {text}", level="warning" if kind == "warning" else "info",
                       project_id=item.run.project_id, task_id=item.run.task_id)  # fmt: skip
        except Exception:
            log.exception("could not record: %s", text)
        self.bus.publish("heavy")
