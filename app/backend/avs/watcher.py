"""Watches the project folders, with a timer as the safety net."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from sqlalchemy import select
from watchfiles import watch

from .global_library import NAME as GLOBAL_LIBRARY
from .library import Library
from .models import Project
from .paths import on_wsl, skipped

log = logging.getLogger("avs.watcher")


class Watcher:
    def __init__(self, library: Library, force_polling: bool = False) -> None:
        self.library = library
        # watchfiles always polls under WSL, and polling misses changes within one second. Linux folders do not
        # need that; Windows drives under /mnt send no notifications and do.
        root = library.layout.root.parts
        windows_drive = on_wsl() and len(root) > 2 and root[1] == "mnt" and len(root[2]) == 1
        self.force_polling = force_polling or windows_drive
        self.stop_event = threading.Event()
        self.state, self.last_reconciled = "starting", 0.0
        self._pending: set[str] = set()
        self._pending_lock = threading.Lock()  # two threads use the set
        self._wake = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        for name, target in (("watcher", self._watch), ("sync", self._sync)):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self.stop_event.set()
        self._wake.set()
        for thread in self._threads:
            thread.join(timeout=10)

    def _relevant(self, _change, raw: str) -> bool:
        path = Path(raw)
        layout = self.library.layout
        if path.is_relative_to(layout.global_rules):
            return not path.name.startswith(".")
        if path.is_relative_to(layout.global_library):
            return not any(p.startswith(".") for p in path.relative_to(layout.global_library).parts)
        try:
            parts = path.relative_to(layout.projects).parts
        except ValueError:
            return False
        return len(parts) > 1 and not skipped("/".join(parts[1:]))

    def _watch(self) -> None:
        layout = self.library.layout
        while not self.stop_event.is_set():
            try:
                self.state = "polling" if self.force_polling else "watching"
                for changes in watch(
                    layout.projects, layout.global_rules, layout.global_library, watch_filter=self._relevant, stop_event=self.stop_event,
                    debounce=800, step=100, rust_timeout=1000, force_polling=self.force_polling,
                ):  # fmt: skip
                    paths = [Path(raw) for _, raw in changes]
                    shared = {p for p in paths if p.is_relative_to(layout.global_library)}
                    if shared:
                        self.library.bus.publish(GLOBAL_LIBRARY)
                    paths = [p for p in paths if p not in shared]
                    names = {p.relative_to(layout.projects).parts[0] if p.is_relative_to(layout.projects) else "" for p in paths}
                    with self._pending_lock:
                        self._pending |= names
                    self._wake.set()
            except Exception as error:  # for example, the inotify limit
                self.state = f"unavailable: {error}"
                log.error("file watching stopped (%s); the regular scan continues", error)
                self.stop_event.wait(30)

    def _sync(self) -> None:
        while not self.stop_event.is_set():
            try:
                interval = self.library.preferences().reconcile_seconds
                if time.monotonic() - self.last_reconciled >= interval or not self.last_reconciled:
                    self.library.sync_all()
                    self.last_reconciled = time.monotonic()
            except Exception:  # this thread must survive, or files would silently stop appearing
                log.exception("reconciliation failed")
                self.stop_event.wait(5)
            self._wake.wait(timeout=1)
            self._wake.clear()
            with self._pending_lock:
                batch, self._pending = self._pending, set()
            for name in batch:
                try:
                    self._sync_folder(name)
                except Exception:
                    log.exception("could not process changes in %s", name or "global rules")
                    with self._pending_lock:
                        self._pending.add(name)

    def _sync_folder(self, name: str) -> None:
        if not name:
            return self.library.sync_rules(None)
        with self.library.db.read() as session:
            project_id = session.scalar(select(Project.id).where(Project.dir_name == name, Project.deleted_at.is_(None)))
        if project_id is None:
            return
        self.library.sync_rules(project_id)
        if not self.library.sync_project(project_id):
            with self._pending_lock:
                self._pending.add(name)  # still being written: look again in a second
