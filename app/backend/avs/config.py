"""Process configuration (environment and .env) and the runtime preferences stored in the database."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .paths import linux_path

REPO = Path(__file__).resolve().parents[3]
AGENT_TOOLS = REPO / "app" / "agent_tools"


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


class Env(BaseSettings):
    """Needs a restart to change. Every name has the prefix AVS_, for example AVS_PORT."""

    model_config = SettingsConfigDict(env_prefix="AVS_", env_file=REPO / ".env", extra="ignore", env_ignore_empty=True)

    host: str = "127.0.0.1"
    port: int = Field(8780, ge=1, le=65535)
    allow_remote: bool = False
    allowed_hosts: str = ""  # extra Host header names, comma separated
    require_login: bool = True
    dev_origins: str = ""
    data_root: Path = REPO
    output_dir: str = ""  # Windows or Linux path; empty = output/ in the data folder
    frontend_dir: Path = REPO / "app" / "frontend" / "out"
    claude_bin: str = ""
    require_sandbox: bool = True
    force_polling: bool = False
    log_level: str = "INFO"

    voice_url: str = "http://127.0.0.1:8765"
    voice_cli: str = ""
    voice_token_file: str = ""
    fish_audio_url: str = "https://api.fish.audio"  # another address is only for tests
    blender_bin: str = ""

    @model_validator(mode="after")
    def _safe_binding(self):
        if not is_loopback(self.host) and not (self.allow_remote and self.require_login):
            raise ValueError(
                f"AVS_HOST={self.host} is reachable from other computers. Use 127.0.0.1, or set AVS_ALLOW_REMOTE=true and keep AVS_REQUIRE_LOGIN=true."
            )
        return self


@dataclass(frozen=True)
class Layout:
    root: Path

    @property
    def projects(self) -> Path:
        return self.root / "projects"

    @property
    def global_rules(self) -> Path:
        return self.root / "global_rules"

    @property
    def global_library(self) -> Path:
        return self.root / "global_library"

    @property
    def task_data(self) -> Path:
        return self.root / "task_data"

    @property
    def thumbs(self) -> Path:
        return self.task_data / "cache" / "thumbnails"

    @property
    def database(self) -> Path:
        return self.root / "database"

    @property
    def backups(self) -> Path:
        return self.database / "backups"

    @property
    def config(self) -> Path:
        return self.root / "config"

    def create(self) -> None:
        for path in (self.projects, self.global_rules, self.thumbs, self.backups, self.config):
            path.mkdir(parents=True, exist_ok=True)
        if not self.global_library.exists():  # only the first time: the user may remove these folders
            for name in ("characters", "environments", "styles", "audio"):
                (self.global_library / name).mkdir(parents=True)
        for private in (self.database, self.config, self.task_data):
            private.chmod(0o700)


class Preferences(BaseModel):
    """Changeable in Settings while the app runs."""

    max_concurrent_tasks: int = Field(2, ge=1, le=8)
    cpu_percent: int = Field(50, ge=10, le=100)  # the part of the processor that tasks may use, all together
    task_timeout_minutes: int = Field(180, ge=1, le=1440)  # without the time in which its commands run
    command_timeout_minutes: int = Field(360, ge=10, le=1440)  # the longest that one shell command, such as a render, may take
    idle_timeout_minutes: int = Field(75, ge=1, le=720)
    approval_timeout_minutes: int = Field(60, ge=1, le=720)
    auto_retry_transient: int = Field(1, ge=0, le=5)
    resume_interrupted: bool = False
    model: str = Field("", max_length=100, pattern=r"^[A-Za-z0-9._\-\[\]:/]*$")
    effort: Literal["", "low", "medium", "high", "xhigh", "max"] = ""
    max_budget_usd: float = Field(0, ge=0, le=1000)
    allow_web: bool = True
    confirm_deletes: bool = True
    confirm_installs: bool = True
    confirm_blender: bool = True
    auto_approve: bool = False  # answers the questions above by itself, one program at a time
    output_dir: str = Field("", max_length=1000)  # empty = AVS_OUTPUT_DIR
    version_copy_limit_mb: int = Field(10, ge=0, le=500)
    reconcile_seconds: int = Field(60, ge=5, le=3600)
    extra_readonly_paths: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("extra_readonly_paths")
    @classmethod
    def _absolute(cls, paths: list[str]) -> list[str]:
        paths = [linux_path(p) for p in paths]
        for path in paths:
            if not Path(path).is_absolute():
                raise ValueError(f"{path} is not an absolute path")
        return paths
