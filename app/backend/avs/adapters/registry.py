"""The list of tools, their last known health, and the text Claude receives about them."""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from ..claude_cli import ClaudeCli
from ..config import Env, Layout
from ..db import Database
from ..errors import StudioError, conflict, not_found
from ..models import Integration, now
from ..sandbox import python
from .base import Adapter, Health
from .blender import Blender
from .fish_audio import FishAudio
from .local_tools import CommandTool, FFmpeg, optional_tools
from .voice_studio import VoiceStudio

log = logging.getLogger("avs.adapters")
CONFIGURABLE = {"voice_studio": {"url", "transport"}, "fish_audio": {"model", "connector"}}


class Registry:
    def __init__(self, env: Env, layout: Layout, db: Database, cli: ClaudeCli) -> None:
        self.db = db
        self._cache: dict[str, tuple[float, Health]] = {}
        self._lock = threading.Lock()
        self.adapters: dict[str, Adapter] = {}
        for adapter in (
            FFmpeg(),
            VoiceStudio(env, lambda: self.config("voice_studio")),
            FishAudio(env, layout, lambda: self.config("fish_audio"), cli.mcp_servers),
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

    def configure(self, name: str, values: dict, confirm: bool = False) -> None:
        """Changes the given values and keeps the others."""
        if name not in CONFIGURABLE:
            raise not_found("That setting")
        if name == "fish_audio" and values.get("connector") and not self.config(name).get("connector"):
            if not confirm:
                raise conflict("Tasks can then spend the credits of your Fish Audio account. This needs your confirmation.", code="confirmation_required")
            state = self.adapters[name].connector.state(fresh=True)
            if not state.prefix:
                raise StudioError("fish_not_connected", state.problem, status=409, hint=state.fix)
        with self.db.write() as session:
            row = self._row(session, name)
            row.config = {k: v for k, v in {**row.config, **values}.items() if k in CONFIGURABLE[name] and v}
        self._forget(name)

    def set_key(self, name: str, key: str | None) -> None:
        """Saves the API key of a service, or deletes it. It is never read back."""
        adapter = self.adapters.get(name)
        if not isinstance(adapter, FishAudio):
            raise not_found("That setting")
        if key is None:
            adapter.delete_key()
        else:
            adapter.save_key(key)
        self._forget(name)

    def connector(self) -> str:
        """The prefix of the Fish Audio tools that a task may use, or nothing."""
        return self.health("fish_audio").facts.get("connector", "")

    def _forget(self, name: str) -> None:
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
            if max_age == 0:
                self.adapters[name].forget()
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
                "key_saved": getattr(a, "key_saved", None),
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

    def first(self, kind: type[Adapter], name: str | None = None) -> Adapter:
        """The named tool, or the first one of this kind that works."""
        if name:
            if not isinstance(adapter := self.adapters.get(name), kind):
                raise not_found("That provider")
            if not (health := self.health(name)).usable:
                raise StudioError(f"{name}_unavailable", f"{adapter.title} cannot be used: {health.detail}", status=503, hint=health.fix or None)
            return adapter
        for name, adapter in self.adapters.items():
            if isinstance(adapter, kind) and self.health(name).usable:
                return adapter
        raise StudioError(f"no_{kind.kind}_provider", f"No {kind.kind} provider is available right now.", status=503,
                          hint="Tell the user to check the Integrations page.")  # fmt: skip
