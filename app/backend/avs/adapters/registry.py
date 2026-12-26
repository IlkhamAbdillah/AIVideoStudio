"""The list of tools, their last known health, and the text Claude receives about them."""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from ..config import Env, Layout
from ..db import Database
from ..errors import StudioError, not_found
from ..models import Integration, now
from ..sandbox import python
from .base import Adapter, Health, ImageProvider, VoiceProvider
from .blender import Blender
from .comfyui import ComfyUI
from .local_tools import CommandTool, FFmpeg, optional_tools
from .voice_studio import VoiceStudio

log = logging.getLogger("avs.adapters")
CONFIGURABLE = {"voice_studio": {"url", "transport"}, "comfyui": {"url"}}


class Registry:
    def __init__(self, env: Env, layout: Layout, db: Database) -> None:
        self.db = db
        self._cache: dict[str, tuple[float, Health]] = {}
        self._lock = threading.Lock()
        self.adapters: dict[str, Adapter] = {}
        for adapter in (
            FFmpeg(),
            VoiceStudio(env, lambda: self.config("voice_studio")),
            ComfyUI(env, lambda: self.config("comfyui")),
            Blender(env.blender_bin),
            *optional_tools(python()),
            *self._custom(layout),
        ):
            self.adapters[adapter.name] = adapter

    @staticmethod
    def _custom(layout: Layout) -> list[Adapter]:
        """config/tools.json lets the user describe further command line tools. It is read from disk only."""
        path = layout.config / "tools.json"
        if not path.is_file():
            return []
        found = []
        try:
            for item in json.loads(path.read_text("utf-8")):
                command = item["check"]
                if not (isinstance(command, list) and command and all(isinstance(c, str) for c in command)):
                    raise ValueError("'check' must be a list of words")
                found.append(CommandTool(item["name"], item.get("title", item["name"]), item["kind"], command,
                                         item.get("usage", ""), item.get("fix", ""), item.get("about", "")))  # fmt: skip
        except (ValueError, KeyError, TypeError) as error:
            log.error("config/tools.json is not valid and was ignored: %s", error)
            return []
        return found

    def config(self, name: str) -> dict:
        with self.db.read() as session:
            return dict(session.scalar(select(Integration.config).where(Integration.name == name)) or {})

    def configure(self, name: str, values: dict) -> None:
        if name not in CONFIGURABLE:
            raise not_found("That setting")
        with self.db.write() as session:
            row = self._row(session, name)
            row.config = {k: v for k, v in values.items() if k in CONFIGURABLE[name] and v}
        with self._lock:
            self._cache.pop(name, None)

    @staticmethod
    def _row(session, name: str) -> Integration:
        row = session.scalar(select(Integration).where(Integration.name == name))
        if row is None:
            row = Integration(name=name, config={})
            session.add(row)
        return row

    def health(self, name: str, max_age: float = 30) -> Health:
        with self._lock:
            cached = self._cache.get(name)
        if cached and time.monotonic() - cached[0] < max_age:
            return cached[1]
        try:
            result = self.adapters[name].health()
        except Exception as error:
            log.exception("health check of %s failed", name)
            result = Health("unavailable", f"The check failed: {type(error).__name__}.")
        with self._lock:
            self._cache[name] = (time.monotonic(), result)
        return result

    def all_health(self, max_age: float = 30) -> dict[str, Health]:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = dict(zip(self.adapters, pool.map(lambda n: self.health(n, max_age), self.adapters), strict=True))
        with self.db.write() as session:
            for name, health in results.items():
                row = self._row(session, name)
                row.status, row.detail, row.checked_at = health.status, health.detail, now()
        return results

    def view(self, max_age: float = 30) -> list[dict]:
        health = self.all_health(max_age)
        return [
            {
                "name": a.name, "title": a.title, "kind": a.kind, "about": a.about, "configurable": sorted(CONFIGURABLE.get(a.name, ())),
                "config": self.config(a.name) if a.name in CONFIGURABLE else {}, "default_url": getattr(a, "url", None),
                **health[a.name].view(),
            }
            for a in self.adapters.values()
        ]  # fmt: skip

    def guide(self) -> str:
        """Only tools that answered just now are offered to Claude."""
        health = self.all_health(max_age=10)
        usable = [a.guide(health[a.name]) for a in self.adapters.values()]
        missing = [f"- {a.title}: {health[a.name].detail}" for a in self.adapters.values() if not health[a.name].usable]
        text = "\n\n".join(g for g in usable if g)
        return text + ("\n\nNot available right now:\n" + "\n".join(missing) if missing else "")

    def first(self, kind: type[Adapter]) -> Adapter:
        for name, adapter in self.adapters.items():
            if isinstance(adapter, kind) and self.health(name).usable:
                return adapter
        label = {VoiceProvider: "voice", ImageProvider: "image"}[kind]
        raise StudioError(f"no_{label}_provider", f"No {label} provider is available right now.", status=503,
                          hint="Tell the user to check the Integrations page.")  # fmt: skip
