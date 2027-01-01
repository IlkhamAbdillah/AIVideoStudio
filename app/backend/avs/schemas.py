"""Request bodies. Everything a browser can send is checked here first."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FormatKind = Literal["long", "short"]
Target = Literal["long", "short", "both"]
TaskType = Literal["production", "script_revision", "scene_revision", "visual_revision", "audio_revision", "video_revision", "general"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FormatIn(Body):
    kind: FormatKind
    enabled: bool = True
    width: int = Field(ge=128, le=7680, multiple_of=2)
    height: int = Field(ge=128, le=7680, multiple_of=2)
    fps: float = Field(ge=1, le=120)
    target_seconds: int | None = Field(None, ge=1, le=36000)


DEFAULT_FORMATS = {
    "long": FormatIn(kind="long", width=1920, height=1080, fps=30),
    "short": FormatIn(kind="short", width=1080, height=1920, fps=30),
}


class ProjectIn(Body):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=5000)
    instructions: str = Field("", max_length=20000)
    formats: list[FormatIn] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def _formats(self):
        kinds = [f.kind for f in self.formats]
        if len(set(kinds)) != len(kinds):
            raise ValueError("Each format can be listed once.")
        if not any(f.enabled for f in self.formats):
            raise ValueError("Choose at least one format.")
        return self


class ProjectPatch(Body):
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = Field(None, max_length=5000)
    instructions: str | None = Field(None, max_length=20000)
    formats: list[FormatIn] | None = Field(None, max_length=2)
    archived: bool | None = None
    thumbnail_asset_id: int | None = Field(None, description="A picture of this project. null removes the thumbnail, but not the file.")


class TaskIn(Body):
    type: TaskType = "general"
    instruction: str = Field(min_length=3, max_length=50000)
    target_format: Target
    scope: Literal["project", "format"] = "project"
    scene_ref: str = Field("", max_length=200)
    affected_files: list[str] = Field(default_factory=list, max_length=50)
    request_key: str | None = Field(None, max_length=80, description="The same key never creates a second task.")


class ReplyIn(Body):
    message: str = Field(min_length=1, max_length=20000)
    request_key: str | None = Field(None, max_length=80)
    shared_files: bool = Field(False, description="Lets the task change shared files too, although it was limited to its format.")


class RuleChangesIn(Body):
    conflicts: list[Annotated[int, Field(ge=0)]] = Field(min_length=1, max_length=50, description="Positions in `rule_conflicts` of the result.")
    message: str = Field("", max_length=20000)
    request_key: str | None = Field(None, max_length=80)


class ChatIn(Body):
    message: str = Field(min_length=1, max_length=20000)


class NewChatIn(ChatIn):
    project_id: int | None = Field(None, description="Leave out for the global chat.")


class PlanStartIn(Body):
    until: int = Field(ge=1, le=100, description="The last step to carry out. The first open one starts now.")


class FolderIn(Body):
    path: str = Field(min_length=1, max_length=500)


class LibraryMoveIn(Body):
    path: str = Field(min_length=1, max_length=500)
    folder: str = Field(max_length=500, description="Empty for the top of the library.")


class RetryIn(Body):
    mode: Literal["resume", "fresh"] = "resume"


class RuleIn(Body):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    name: str = Field(max_length=100)
    content: str = Field(max_length=70000)
    base_version: int | None = None
    note: str = Field("", max_length=300)


class RuleAddIn(Body):
    name: str = Field(max_length=100)
    text: str = Field(min_length=1, max_length=70000)
    note: str = Field("", max_length=300)


class DecisionIn(Body):
    decision: Literal["approve", "deny"]


class IntegrationIn(Body):
    url: str = Field("", max_length=300, pattern=r"^(https?://[^\s/]+(/\S*)?)?$")
    transport: Literal["", "auto", "api", "cli"] = ""
    # A name that Fish Audio does not know would be billed as s3-pro, so only known ones are accepted.
    model: Literal["", "s3-pro", "s3-pro-free", "drama-3", "s2.1-pro"] = ""
    connector: Literal["", "on"] = Field("", description="Fish Audio: tasks use the connection of the user's own Claude Code.")
    confirm: bool = Field(False, description="Required to turn the connector on, because tasks can then spend credits.")


class KeyIn(Body):
    key: str = Field(max_length=1000)


class CleanupIn(Body):
    items: dict[Literal["drafts", "frames", "caches", "temporary", "versions"], str] = Field(min_length=1)


class MoveIn(Body):
    to: Literal["storage", "workspace"]


class PreferencesIn(Body):
    values: dict
    confirm: bool = Field(False, description="Required when folders outside the projects are opened to tasks.")


class LoginIn(Body):
    key: str = Field(max_length=200)


# ---- requests of a running task ----


class ToolCall(Body):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=False)
    tool: str
    input: dict
    id: str | None = None


class NextVersion(Body):
    format: FormatKind
    draft: bool = False


class FileRef(Body):
    path: str = Field(min_length=1, max_length=1000)
    format: FormatKind | None = None


VoiceService = Literal["voice_studio", "fish_audio"]


class VoiceIn(Body):
    provider: VoiceService | None = None
    text: str = Field(min_length=1, max_length=8000)
    voice: str | None = Field(None, max_length=200)
    language: str | None = Field(None, max_length=20)
    style: str | None = Field(None, max_length=1000)
    pace: Literal["slow", "normal", "fast"] | None = None
    out: str = Field(max_length=1000)


class VoiceSave(Body):
    url: str = Field(max_length=4000)
    out: str = Field(max_length=1000)


class SoundQuery(Body):
    kind: Literal["sfx", "music"]
    search: str = Field("", max_length=200)


class SoundCopy(Body):
    kind: Literal["sfx", "music"]
    name: str = Field(min_length=1, max_length=500)
    out: str = Field(max_length=1000)


class BlenderIn(Body):
    script: str = Field(min_length=1, max_length=1000)
    out: str = Field(min_length=1, max_length=1000)
    blend: str | None = Field(None, max_length=1000)
    # Plain values only: no quotes, brackets or spaces, so that they cannot carry code past the approval of the script.
    values: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_.,:=/+-]{1,200}$")]] = Field(default_factory=list, max_length=40)
