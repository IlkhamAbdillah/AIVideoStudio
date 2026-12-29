from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Health:
    """`status`: ready | limited | unavailable. `detail` and `fix` are shown to the user."""

    status: str
    detail: str
    fix: str = ""
    facts: dict = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return self.status != "unavailable"

    def view(self) -> dict:
        return asdict(self)


class Adapter(ABC):
    name: str
    title: str
    kind: str  # voice | animation | composition | rendering | inspection
    about: str = ""

    @abstractmethod
    def health(self) -> Health:
        """Check what is really there. Never assume."""

    def forget(self) -> None:
        """The next check must not use an earlier answer."""
        return

    def guide(self, health: Health) -> str:
        """What Claude is told about this tool. Empty when it cannot be used."""
        return ""


class VoiceProvider(Adapter):
    kind = "voice"

    @abstractmethod
    def voices(self, search: str = "", language: str = "") -> list[dict]: ...

    @abstractmethod
    def generate(
        self,
        *,
        project_key: str,
        project_name: str,
        scene: str,
        text: str,
        voice: str | None,
        language: str | None,
        style: str | None,
        pace: str | None,
        target: Path,
    ) -> dict:
        """Write one audio file to `target` and return facts about it."""  # fmt: skip


class SoundProvider(Adapter):
    """Stored sound effects and music."""

    kind = "sound"

    @abstractmethod
    def sounds(self, kind: str, search: str = "") -> list[dict]: ...

    @abstractmethod
    def copy_sound(self, kind: str, name: str, target: Path) -> None: ...
