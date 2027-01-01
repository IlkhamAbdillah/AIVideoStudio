"""Database tables. Media files stay on disk; only facts about them are stored here."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, String, Text, TypeDecorator, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """SQLite drops time zones, so store naive UTC and hand back aware values."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(UTC).replace(tzinfo=None) if value is not None else None

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None else None


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime, dict: JSON, list: JSON}


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    instructions: Mapped[str] = mapped_column(Text, default="")
    dir_name: Mapped[str] = mapped_column(String(120), unique=True)
    location: Mapped[str | None] = mapped_column(Text)  # full path when moved to another drive
    thumbnail_asset_id: Mapped[int | None]  # a picture of this project, chosen by the user
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)
    archived_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]
    formats: Mapped[list[ProjectFormat]] = relationship(back_populates="project", cascade="all, delete-orphan", order_by="ProjectFormat.kind")


class ProjectFormat(Base):
    __tablename__ = "project_formats"
    __table_args__ = (UniqueConstraint("project_id", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    kind: Mapped[str] = mapped_column(String(10))  # long | short
    enabled: Mapped[bool] = mapped_column(default=True)
    width: Mapped[int]
    height: Mapped[int]
    fps: Mapped[float]
    target_seconds: Mapped[int | None]
    # not_started | planned | in_production | in_progress | ready | needs_input | failed
    status: Mapped[str] = mapped_column(String(20), default="not_started")
    status_task_id: Mapped[int | None]
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)
    project: Mapped[Project] = relationship(back_populates="formats")


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (Index("ix_tasks_queue", "status", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    instruction: Mapped[str] = mapped_column(Text)
    target_format: Mapped[str] = mapped_column(String(10))  # long | short | both
    scope: Mapped[str] = mapped_column(String(10), default="project")  # project | format
    scene_ref: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str] = mapped_column(Text, default="")
    outcome: Mapped[str | None] = mapped_column(String(20))
    result: Mapped[dict | None]
    checks: Mapped[list | None]
    rule_versions: Mapped[dict | None]
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(Text)
    error_hint: Mapped[str | None] = mapped_column(Text)
    recoverable: Mapped[bool] = mapped_column(default=False)
    attempts: Mapped[int] = mapped_column(default=0)
    auto_retries: Mapped[int] = mapped_column(default=0)
    next_mode: Mapped[str] = mapped_column(String(10), default="fresh")  # fresh | resume
    parent_task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"))
    session_id: Mapped[str | None] = mapped_column(String(60))
    request_key: Mapped[str | None] = mapped_column(String(80), unique=True)
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    planning: Mapped[bool] = mapped_column(default=False)  # reads and plans, makes nothing; its result holds the plan
    plan_task_id: Mapped[int | None]  # the planning task this one carries out a step of
    plan_step: Mapped[int | None]  # from 1
    answers: Mapped[list | None]  # what the user decided when the task asked: message, at, attempt, asked, request_key
    plan_until: Mapped[int | None]  # on the planning task: steps up to this one start by themselves
    plan_closed_at: Mapped[datetime | None]  # on the planning task: the user is done with it, although steps are left
    not_before: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    executions: Mapped[list[TaskExecution]] = relationship(order_by="TaskExecution.id", cascade="all, delete-orphan")
    outputs: Mapped[list[TaskOutput]] = relationship(order_by="TaskOutput.path", cascade="all, delete-orphan")


class TaskExecution(Base):
    __tablename__ = "task_executions"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    attempt: Mapped[int]
    mode: Mapped[str] = mapped_column(String(10))
    pid: Mapped[int | None]
    pid_started: Mapped[str | None] = mapped_column(String(40))  # guards against PID reuse
    session_id: Mapped[str | None] = mapped_column(String(60))
    cli_version: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(100))
    command: Mapped[list | None]
    log_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="running")
    exit_code: Mapped[int | None]
    stderr_tail: Mapped[str | None] = mapped_column(Text)
    usage: Mapped[dict | None]
    cost_usd: Mapped[float | None]
    turns: Mapped[int | None]
    started_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]


class TaskOutput(Base):
    __tablename__ = "task_outputs"
    __table_args__ = (UniqueConstraint("task_id", "path"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    path: Mapped[str] = mapped_column(Text)
    change: Mapped[str] = mapped_column(String(10))  # created | modified | deleted
    size: Mapped[int | None] = mapped_column(BigInteger)
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"))


class Asset(Base):
    __tablename__ = "assets"
    __table_args__ = (UniqueConstraint("project_id", "path"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    path: Mapped[str] = mapped_column(Text)  # relative to the project folder, with forward slashes
    kind: Mapped[str] = mapped_column(String(10), index=True)  # image audio video document data code other
    mime: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(BigInteger)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)
    inode: Mapped[int] = mapped_column(BigInteger)
    media: Mapped[dict | None]
    version: Mapped[int] = mapped_column(default=1)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"))
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)
    missing_at: Mapped[datetime | None]


class AssetVersion(Base):
    __tablename__ = "asset_versions"
    __table_args__ = (UniqueConstraint("asset_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), index=True)
    number: Mapped[int]
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    stored_path: Mapped[str | None] = mapped_column(Text)  # relative to the project folder
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"))
    created_at: Mapped[datetime] = mapped_column(default=now)


class VideoOutput(Base):
    __tablename__ = "video_outputs"
    __table_args__ = (UniqueConstraint("project_id", "format", "kind", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"))
    format: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(10))  # final | render
    version: Mapped[int]
    path: Mapped[str] = mapped_column(Text)
    stored_path: Mapped[str | None] = mapped_column(Text)
    inode: Mapped[int] = mapped_column(BigInteger)
    size: Mapped[int] = mapped_column(BigInteger)
    media: Mapped[dict]
    exported_path: Mapped[str | None] = mapped_column(Text)  # the copy in the output folder
    created_at: Mapped[datetime] = mapped_column(default=now)


class RuleSet(Base):
    __tablename__ = "rule_sets"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), index=True)  # NULL = global
    name: Mapped[str] = mapped_column(String(100))
    path: Mapped[str] = mapped_column(Text)  # relative to the global rules or project folder
    versions: Mapped[list[RuleVersion]] = relationship(order_by="RuleVersion.number", cascade="all, delete-orphan")


class RuleVersion(Base):
    __tablename__ = "rule_versions"
    __table_args__ = (UniqueConstraint("rule_set_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_set_id: Mapped[int] = mapped_column(ForeignKey("rule_sets.id"), index=True)
    number: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(10))  # template | app | disk
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)


class Revision(Base):
    __tablename__ = "revisions"
    __table_args__ = (UniqueConstraint("project_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), unique=True)
    number: Mapped[int]
    kind: Mapped[str] = mapped_column(String(30))
    target_format: Mapped[str] = mapped_column(String(10))
    affected_files: Mapped[list] = mapped_column(default=list)
    base_videos: Mapped[list] = mapped_column(default=list)
    new_videos: Mapped[list] = mapped_column(default=list)
    changed_files: Mapped[list] = mapped_column(default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None]


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    tool: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # approved auto denied expired
    created_at: Mapped[datetime] = mapped_column(default=now)
    decided_at: Mapped[datetime | None]


class Chat(Base):
    __tablename__ = "chats"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), index=True)  # NULL = the global chat
    title: Mapped[str] = mapped_column(String(200))
    session_id: Mapped[str | None] = mapped_column(String(60))
    session_cost: Mapped[float | None]  # what the session had cost after its last complete answer
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)
    messages: Mapped[list[ChatMessage]] = relationship(order_by="ChatMessage.id", cascade="all, delete-orphan")


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # user | assistant
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10))  # running | done | failed | cancelled
    error: Mapped[str | None] = mapped_column(Text)
    error_hint: Mapped[str | None] = mapped_column(Text)
    usage: Mapped[dict | None]  # tokens, as Claude Code reports them at the end of an answer
    cost_usd: Mapped[float | None]
    created_at: Mapped[datetime] = mapped_column(default=now)


class ActivityLog(Base):
    __tablename__ = "activity_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now, index=True)
    level: Mapped[str] = mapped_column(String(10), default="info")
    category: Mapped[str] = mapped_column(String(20), index=True)  # project task file rule security system
    message: Mapped[str] = mapped_column(Text)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"))
    data: Mapped[dict | None]


class Integration(Base):
    __tablename__ = "integrations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40), unique=True)
    config: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="unknown")
    detail: Mapped[str] = mapped_column(Text, default="")
    checked_at: Mapped[datetime | None]


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict]
