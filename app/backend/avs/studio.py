"""Wires the services together and holds the operations behind the API."""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import threading
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import chains, context, global_library, media, plans, rules
from .activity import record
from .adapters.registry import Registry
from .chat import Chats
from .claude_cli import ClaudeCli
from .config import Env, Layout, Preferences
from .db import Database
from .errors import StudioError, conflict, invalid, not_found
from .events import EventBus
from .exporter import Exporter, check_output_dir
from .heavy import HeavyWork
from .library import Library
from .load import LoadMonitor
from .models import Approval, AppSetting, Asset, AssetVersion, Project, ProjectFormat, Revision, Task, VideoOutput, now
from .paths import WORKSPACE, existing_file, inside, linux_path, slugify
from .runner import FINISHED, Runner, write_project_files
from .sandbox import check_readonly_path
from .schemas import FormatIn, ProjectIn, ProjectPatch, TaskIn
from .security import load_key
from .storage import Storage
from .watcher import Watcher

log = logging.getLogger("avs")


class Studio:
    def __init__(self, env: Env, cli: ClaudeCli | None = None) -> None:
        self.env = env
        self.layout = Layout(env.data_root.expanduser().resolve())
        self.layout.create()
        self._single = self._only_instance()
        self.key = load_key(self.layout.config)
        self.db = Database(self.layout.database)
        self.db.migrate()
        self.bus = EventBus()
        self._preferences: Preferences | None = None
        self.cli = cli or ClaudeCli(env.claude_bin)
        self.registry = Registry(env, self.layout, self.db, self.cli)
        self.library = Library(self.layout, self.db, self.bus, self.preferences)
        self.exporter = Exporter(self.layout, self.db, self.bus, self.library, self.output_dir)
        self.runner = Runner(env, self.layout, self.db, self.bus, self.library, self.registry, self.cli, self.preferences)
        self.storage = Storage(self.layout, self.db, self.bus, self.library, self.runner, self.output_dir)
        self.chats = Chats(self.runner, self.storage.require_workspace)
        self.storage.chatting = self.chats.busy
        self.load = LoadMonitor(lambda: bool(self.runner.running))
        self.heavy = HeavyWork(self.runner, self.db, self.bus)
        self.runner.on_completed = self._continue_plan
        self.watcher = Watcher(self.library, env.force_polling)
        self._backup_stop = threading.Event()

    def _only_instance(self):
        """Two backends on one database would start tasks twice."""
        handle = (self.layout.database / "instance.lock").open("w")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("AI Video Studio is already running for this data folder.") from None
        return handle

    def start(self) -> None:
        with self.db.write() as session:
            rules.ensure(session, self.layout, None)
        self.storage.recover()
        self.chats.start()
        self.runner.start()
        self.watcher.start()
        self.exporter.start()
        self.load.start()
        self.heavy.start()
        threading.Thread(target=self._daily_backup, name="backup", daemon=True).start()

    def stop(self) -> None:
        self._backup_stop.set()
        self.bus.close()
        self.chats.stop()
        self.runner.stop()
        self.storage.stop()
        self.watcher.stop()
        self.exporter.stop()
        self.load.stop()
        self.heavy.stop()
        self.db.dispose()
        self._single.close()

    def _daily_backup(self) -> None:
        while not self._backup_stop.is_set():
            last = self.db.last_backup()
            if last is None or now() - last > timedelta(hours=24):
                try:
                    self.db.backup("daily")
                except Exception:
                    log.exception("the daily database backup failed")
            self._backup_stop.wait(3600)

    # ---- preferences ----

    def preferences(self) -> Preferences:
        if self._preferences is None:
            with self.db.read() as session:
                row = session.get(AppSetting, "preferences")
            self._preferences = Preferences(**(row.value if row else {}))
        return self._preferences

    def default_output_dir(self) -> Path:
        return Path(linux_path(self.env.output_dir)) if self.env.output_dir else self.layout.root / "output"

    def output_dir(self) -> Path:
        chosen = self.preferences().output_dir
        return Path(chosen) if chosen else self.default_output_dir()

    def save_preferences(self, values: dict, confirm: bool) -> Preferences:
        old = self.preferences()
        unknown = set(values) - set(Preferences.model_fields)
        if unknown:
            raise invalid(f"Unknown settings: {', '.join(sorted(unknown))}.")
        new = Preferences.model_validate({**old.model_dump(), **values})
        new.extra_readonly_paths = list(dict.fromkeys(str(check_readonly_path(p, self.layout)) for p in new.extra_readonly_paths))
        if new.output_dir and new.output_dir != old.output_dir:
            folder = check_output_dir(new.output_dir, self.layout)
            new.output_dir = "" if folder == self.default_output_dir().resolve() else str(folder)
        added = set(new.extra_readonly_paths) - set(old.extra_readonly_paths)
        weaker = [n for n in ("confirm_deletes", "confirm_installs", "confirm_blender") if getattr(old, n) and not getattr(new, n)]
        weaker += ["auto_approve"] if new.auto_approve and not old.auto_approve else []
        if (added or weaker) and not confirm:
            raise conflict("This change gives tasks more freedom and needs your confirmation.", code="confirmation_required")
        with self.db.write() as session:
            session.merge(AppSetting(key="preferences", value=new.model_dump()))
            changed = [k for k, v in new.model_dump().items() if v != getattr(old, k)]
            if changed:
                record(session, "security" if added or weaker else "system", f"Settings changed: {', '.join(changed)}")
        self._preferences = new
        self.runner.wake()
        self.exporter.wake()
        if new.auto_approve != old.auto_approve:
            self.bus.publish("approvals")
        return new

    # ---- projects ----

    def project(self, session: Session, project_id: int) -> Project:
        project = session.get(Project, project_id)
        if project is None or project.deleted_at:
            raise not_found("The project")
        return project

    def create_project(self, data: ProjectIn) -> int:
        with self.db.write() as session:
            number = (session.scalar(select(func.max(Project.id))) or 0) + 1
            project = Project(id=number, name=data.name, description=data.description, instructions=data.instructions,
                              dir_name=f"project-{number:03d}-{slugify(data.name)}")  # fmt: skip
            session.add(project)
            session.flush()
            self._apply_formats(session, project, data.formats)
            root = self.library.root(project)
            if root.exists():
                raise conflict(f"The folder {root.name} already exists.", "Move it away, then try again.")
            for folder in WORKSPACE:
                (root / folder).mkdir(parents=True)
            rules.ensure(session, self.layout, project)
            record(session, "project", f"Project “{project.name}” created.", project_id=project.id)
        write_project_files(self.db, self.library, number)
        self.library.sync_project(number, final=True)
        self.bus.publish("project", project_id=number)
        return number

    @staticmethod
    def _apply_formats(session: Session, project: Project, formats: list[FormatIn]) -> None:
        rows = {f.kind: f for f in project.formats}
        for item in formats:
            row = rows.get(item.kind)
            if row is None:
                row = ProjectFormat(kind=item.kind)
                project.formats.append(row)
            for name in ("enabled", "width", "height", "fps", "target_seconds"):
                setattr(row, name, getattr(item, name))
        if not any(f.enabled for f in project.formats):
            raise invalid("Choose at least one format.")
        session.flush()

    def update_project(self, project_id: int, data: ProjectPatch) -> None:
        with self.db.write() as session:
            project = self.project(session, project_id)
            if project_id in self.library.paused:
                self.storage.require_workspace(project)
            changes = data.model_dump(exclude_unset=True, exclude={"formats", "archived", "thumbnail_asset_id"})
            for name, value in changes.items():
                if value is not None:
                    setattr(project, name, value)
            if data.formats:
                self._apply_formats(session, project, data.formats)
            if "thumbnail_asset_id" in data.model_fields_set:
                if data.thumbnail_asset_id is not None:
                    self._require_picture(session, project_id, data.thumbnail_asset_id)
                project.thumbnail_asset_id = data.thumbnail_asset_id
            if data.archived is not None and data.archived != bool(project.archived_at):
                if data.archived and self._active(session, project_id):
                    raise conflict("This project has tasks that are queued or running.", "Cancel them first.")
                project.archived_at = now() if data.archived else None
            project.updated_at = now()
            record(session, "project", f"Project “{project.name}” updated.", project_id=project_id,
                   fields=sorted(data.model_dump(exclude_unset=True)))  # fmt: skip
        write_project_files(self.db, self.library, project_id)
        self.bus.publish("project", project_id=project_id)

    @staticmethod
    def _require_picture(session: Session, project_id: int, asset_id: int) -> None:
        asset = session.get(Asset, asset_id)
        if asset is None or asset.project_id != project_id or asset.missing_at:
            raise not_found("The picture")
        readable = asset.path.lower().endswith(".svg") or (asset.media or {}).get("width") or not media.available()
        if asset.kind != "image" or not readable:
            raise invalid("This file is not a picture that can be shown.", "Choose a PNG, JPEG or WebP file.")

    @staticmethod
    def _active(session: Session, project_id: int) -> int:
        return session.scalar(select(func.count()).select_from(Task).where(Task.project_id == project_id, Task.status.not_in(FINISHED)))

    def delete_project(self, project_id: int, confirm: str) -> Path:
        """Removes the project from the app. Its folder is moved to projects/.trash, never erased."""
        with self.db.write() as session:
            project = self.project(session, project_id)
            if confirm != project.name:
                raise invalid("Type the exact project name to confirm.", code="confirmation_required")
            if self._active(session, project_id):
                raise conflict("This project has tasks that are queued or running.", "Cancel them first.")
            if self.chats.busy(project_id):
                raise conflict("Claude is still answering in the chat of this project.", "Wait for the answer or stop it first.")
            if project_id in self.library.paused:
                self.storage.require_workspace(project)
            root = self.library.root(project)
            target = root.parent / ".trash" / f"{project.dir_name}-{now():%Y%m%d-%H%M%S}"
            target.parent.mkdir(exist_ok=True)
            if root.is_dir():
                shutil.move(root, target)
            project.deleted_at = now()
            record(session, "project", f"Project “{project.name}” deleted. Its files are in {target}.", level="warning",
                   project_id=project_id)  # fmt: skip
        self.bus.publish("project", project_id=project_id)
        return target

    # ---- tasks ----

    def create_task(self, project_id: int, data: TaskIn) -> tuple[int, bool]:
        """Returns (task id, created). The same request key returns the task that already exists."""
        with self.db.write() as session:
            if data.request_key and (old := session.scalar(select(Task).where(Task.request_key == data.request_key))):
                return old.id, False
            project = self.project(session, project_id)
            if project.archived_at:
                raise conflict("This project is archived.", "Restore it before giving new instructions.")
            enabled = {f.kind for f in project.formats if f.enabled}
            wanted = {"long", "short"} if data.target_format == "both" else {data.target_format}
            if not wanted <= enabled:
                raise invalid("The project does not use that format.", "Choose another target, or turn the format on in the project settings.")
            if data.scope == "format" and data.target_format == "both":
                raise invalid("Choose one format to limit the task to it.")
            root = self.library.root(project)
            for path in data.affected_files:
                inside(root, path)
            twin = session.scalar(
                select(Task).where(
                    Task.project_id == project_id, Task.status.not_in(FINISHED), Task.instruction == data.instruction,
                    Task.type == data.type, Task.target_format == data.target_format, Task.scene_ref == data.scene_ref,
                )
            )  # fmt: skip
            if twin:
                raise conflict(f"Task {twin.id} with the same instruction is already waiting or running.", code="duplicate_task")
            task = Task(
                project_id=project_id, type=data.type, instruction=data.instruction, target_format=data.target_format,
                # A production writes scripts, sound and pictures, so it always needs the shared folders.
                scope="project" if data.type == "production" else data.scope, scene_ref=data.scene_ref, request_key=data.request_key,
                planning=data.type == "production",  # always: the user sees a plan before anything is made
            )  # fmt: skip
            if (plan := plans.open_plan(session, project_id)) and plans.stopped(session, plan):
                self._close_plan(session, project, plan)  # the user stopped it and now goes another way
            self._add_task(session, project, task, data.affected_files)
        self._queued(task)
        return task.id, True

    def _add_task(self, session: Session, project: Project, task: Task, affected: list[str]) -> None:
        self.storage.require_workspace(project)
        session.add(task)
        session.flush()
        if task.type.endswith("_revision"):
            formats = ["long", "short"] if task.target_format == "both" else [task.target_format]
            base = []
            for kind in formats:
                video = session.scalar(
                    select(VideoOutput).where(VideoOutput.project_id == project.id, VideoOutput.format == kind, VideoOutput.kind == "final")
                    .order_by(VideoOutput.version.desc())
                )  # fmt: skip
                if video:
                    base.append({"id": video.id, "format": kind, "version": video.version, "path": video.path})
            number = (session.scalar(select(func.max(Revision.number)).where(Revision.project_id == project.id)) or 0) + 1
            session.add(Revision(project_id=project.id, task_id=task.id, number=number, kind=task.type, base_videos=base,
                                 target_format=task.target_format, affected_files=affected))  # fmt: skip
        project.updated_at = now()
        record(session, "task", f"Task {task.id} queued: {task.instruction[:120]}", project_id=project.id, task_id=task.id)

    def _queued(self, task: Task) -> None:
        self.bus.publish("task", task_id=task.id, project_id=task.project_id, status="queued")
        self.runner.wake()

    def task(self, session: Session, task_id: int) -> Task:
        task = session.get(Task, task_id)
        if task is None:
            raise not_found("The task")
        return chains.newest(session, task)

    def retry_task(self, task_id: int, mode: str) -> None:
        with self.db.write() as session:
            task = self.task(session, task_id)
            if task.status not in ("failed", "cancelled"):
                raise conflict("Only failed or cancelled tasks can be retried.")
            self.storage.require_workspace(self.project(session, task.project_id))
            self._requeue(session, task, mode)
            self._resume_plan(session, task)
        self._queued(task)

    @staticmethod
    def _requeue(session: Session, task: Task, mode: str) -> None:
        task.status, task.status_detail, task.cancel_requested, task.finished_at = "queued", "", False, None
        task.next_mode = "resume" if mode == "resume" and task.session_id else "fresh"
        if task.type == "production":
            task.scope = "project"  # older ones could be limited to a format, and then had no place for scripts and sound
        record(session, "task", f"Task {task.id} queued again ({task.next_mode}).", project_id=task.project_id, task_id=task.id)

    def reply(self, task_id: int, message: str, request_key: str | None, shared_files: bool = False) -> int:
        """Answers a task that needs a decision, which then goes on. After any other end, a new task continues the Claude session."""
        with self.db.write() as session:
            if (old := self._sent_before(session, task_id, request_key)) is not None:
                return old
            task, project = self._answerable(session, task_id)
            if task.status == "needs_input":
                self._answer(session, task, project, message, request_key, shared_files)
            else:
                task = self._follow_up(session, task, project, message, request_key, shared_files)
        self._queued(task)
        return task.id

    def approve_rules(self, task_id: int, chosen: list[int], message: str, request_key: str | None) -> int:
        """Saves rule changes that a task proposed, exactly as the user saw them, and lets the task go on."""
        with self.db.write() as session:
            if (old := self._sent_before(session, task_id, request_key)) is not None:
                return old
            task, project = self._answerable(session, task_id)
            if task.status != "needs_input":
                raise conflict("This task no longer waits for a decision.")
            self.storage.require_workspace(project)  # before a rule file is written
            proposed = (task.result or {}).get("rule_conflicts") or []
            if any(n >= len(proposed) or not proposed[n].get("edits") for n in chosen):
                raise invalid("This change has no exact text that could be saved.", "Change the rule yourself, then send an answer.")
            approved = [c for n, c in enumerate(proposed) if n in chosen]
            refused = [c for n, c in enumerate(proposed) if n not in chosen]
            changed = rules.apply(session, self.layout, project, [(c["rule_file"], c["edits"]) for c in approved], f"Proposed by task {task.id}")
            self._answer(session, task, project, context.rules_approved(changed, approved, refused, message), request_key)
        self.library.sync_project(project.id, final=True)
        self.bus.publish("rules", project_id=project.id)
        self._queued(task)
        return task.id

    def _sent_before(self, session: Session, task_id: int, request_key: str | None) -> int | None:
        """The task that a repeated request already reached."""
        if not request_key:
            return None
        task = self.task(session, task_id)
        if any(a["request_key"] == request_key for a in task.answers or []):
            return task.id
        return session.scalar(select(Task.id).where(Task.request_key == request_key))

    def _answerable(self, session: Session, task_id: int) -> tuple[Task, Project]:
        task = self.task(session, task_id)
        project = self.project(session, task.project_id)
        if task.status not in FINISHED:
            raise conflict("This task has not ended yet.")
        if project.archived_at:
            raise conflict("This project is archived.")
        return task, project

    def _answer(self, session: Session, task: Task, project: Project, message: str, request_key: str | None, shared_files: bool = False) -> None:
        """The answer stays with the question, and the same task goes on. So a revision keeps its number."""
        self.storage.require_workspace(project)
        asked = {k: (task.result or {}).get(k) for k in ("outcome", "summary", "questions", "rule_conflicts")}
        answer = {"message": message, "at": now().isoformat(), "attempt": task.attempts, "asked": asked, "request_key": request_key}
        task.answers = [*(task.answers or []), answer]
        task.outcome, task.result, task.checks, task.auto_retries = None, None, None, 0
        if shared_files:
            task.scope = "project"
        if revision := session.scalar(select(Revision).where(Revision.task_id == task.id)):
            revision.finished_at = None
        project.updated_at = now()
        self._requeue(session, task, "resume")

    def _follow_up(self, session: Session, parent: Task, project: Project, message: str, request_key: str | None, shared_files: bool) -> Task:
        # A message after completed work is a new, general request. Otherwise it continues the open work, for example as a new plan.
        still_open = parent.status != "completed"
        task = Task(
            project_id=project.id, type=parent.type if still_open else "general", instruction=message, target_format=parent.target_format,
            scope="project" if shared_files or parent.type == "production" else parent.scope, scene_ref=parent.scene_ref,
            parent_task_id=parent.id, session_id=parent.session_id, request_key=request_key,
            next_mode="resume" if parent.session_id else "fresh", planning=still_open and parent.planning,
            plan_task_id=parent.plan_task_id if still_open else None, plan_step=parent.plan_step if still_open else None,
        )  # fmt: skip
        if parent.status == "planned":
            parent.status = "completed"  # the new plan takes its place
        self._add_task(session, project, task, [])
        self._resume_plan(session, task)
        return task

    # ---- plans ----

    def start_plan(self, task_id: int, until: int) -> int:
        """Starts the next step of a plan, and lets the ones up to `until` follow. Returns the task of the step."""
        with self.db.write() as session:
            plan = self.task(session, task_id)
            number = plans.require_startable(session, plan, until)
            project = self.project(session, plan.project_id)
            if project.archived_at:
                raise conflict("This project is archived.", "Restore it before giving new instructions.")
            task = plans.task_of(session, plan, number)
            if task and task.status == "needs_input":
                raise conflict(f"Step {number} needs your decision first.", f"Answer it in task {chains.number(session, task.id)}.")
            plan.plan_until, plan.status, plan.plan_closed_at = until, "completed", None
            if task is None:
                task = plans.step_task(session, plan, number)
                self._add_task(session, project, task, [])
            elif task.status in FINISHED:  # failed or cancelled
                self.storage.require_workspace(project)
                self._requeue(session, task, "resume")
        self._queued(task)
        self.bus.publish("task", task_id=plan.id, project_id=plan.project_id, status=plan.status)
        return task.id

    def stop_plan(self, task_id: int) -> None:
        """The running step goes on; the ones after it wait for the user."""
        with self.db.write() as session:
            plan = self.task(session, task_id)
            plan.plan_until = None
        self.bus.publish("task", task_id=plan.id, project_id=plan.project_id, status=plan.status)

    def close_plan(self, task_id: int) -> None:
        with self.db.write() as session:
            plan = self.task(session, task_id)
            plans.require_unfinished(session, plan)
            if not plan.plan_closed_at:
                self._close_plan(session, self.project(session, plan.project_id), plan)
        self.bus.publish("task", task_id=plan.id, project_id=plan.project_id, status=plan.status)

    @staticmethod
    def _close_plan(session: Session, project: Project, plan: Task) -> None:
        plan.plan_closed_at, plan.plan_until = now(), None
        if plan.status == "planned":  # no step was started, so nothing waits for the user any more
            plan.status = "completed"
            for row in project.formats:
                if row.status == "planned" and row.status_task_id == plan.id:
                    final = select(VideoOutput.id).where(VideoOutput.project_id == project.id, VideoOutput.format == row.kind, VideoOutput.kind == "final")
                    row.status = "ready" if session.scalar(final.limit(1)) else "not_started"
        record(session, "task", f"The plan of task {plan.id} was closed.", project_id=project.id, task_id=plan.id)

    def reopen_plan(self, task_id: int) -> None:
        with self.db.write() as session:
            plan = self.task(session, task_id)
            plans.require_unfinished(session, plan)
            if plan.plan_closed_at:
                # The step to go on with. It does not start by this, but the plan no longer counts as stopped.
                plan.plan_closed_at, plan.plan_until = None, plans.next_step(session, plan)
                if plans.task_of(session, plan, 1) is None:
                    plan.status = "planned"
                    for row in self.project(session, plan.project_id).formats:
                        if row.status_task_id == plan.id:
                            row.status = "planned"
                record(session, "task", f"The plan of task {plan.id} was opened again.", project_id=plan.project_id, task_id=plan.id)
        self.bus.publish("task", task_id=plan.id, project_id=plan.project_id, status=plan.status)

    @staticmethod
    def _resume_plan(session: Session, task: Task) -> None:
        """Work on a step takes up its plan again, up to this step."""
        if task.plan_task_id and (plan := session.get(Task, task.plan_task_id)):
            plan.plan_closed_at, plan.plan_until = None, plan.plan_until or task.plan_step

    def _continue_plan(self, session: Session, task: Task) -> None:
        """Called inside the write that completes `task`."""
        plan = session.get(Task, task.plan_task_id) if task.plan_task_id else None
        if plan is None or not plan.plan_until or task.plan_step >= plan.plan_until:
            return
        project = session.get(Project, task.project_id)
        if project.archived_at or project.deleted_at or plans.next_step(session, plan) != task.plan_step + 1:
            return
        self._add_task(session, project, plans.step_task(session, plan, task.plan_step + 1), [])

    def decide(self, approval_id: int, approve: bool) -> None:
        with self.db.write() as session:
            approval = session.get(Approval, approval_id)
            if approval is None:
                raise not_found("The request")
            if approval.status != "pending":
                raise conflict(f"This request is already {approval.status}.")
            approval.status, approval.decided_at = "approved" if approve else "denied", now()
            task = session.get(Task, approval.task_id)
            record(session, "security", f"{approval.status.capitalize()} for task {task.id}: {approval.detail[:300]}",
                   project_id=task.project_id, task_id=task.id, reason=approval.reason)  # fmt: skip
        self.bus.publish("approvals")

    # ---- files ----

    def save_upload(self, root: Path, folder: str, name: str) -> tuple[Path, Path]:
        """(temporary path, final path) for an upload. Existing files are never replaced."""
        if not folder.startswith(("references/", "assets/")) and folder not in ("references", "assets"):
            raise invalid("Files can be added to references and assets.")
        return self._new_file(root, folder, name)

    def save_shared_upload(self, folder: str, name: str) -> tuple[Path, Path]:
        """The same for a file of the global library."""
        global_library.locate(self.layout, folder)
        return self._new_file(self.layout.global_library, folder, name)

    @staticmethod
    def _new_file(root: Path, folder: str, name: str) -> tuple[Path, Path]:
        if "/" in name or name.startswith(".") or not name.strip() or len(name.encode()) > 200:
            raise invalid("That file name cannot be used.")
        parent = inside(root, folder)
        parent.mkdir(parents=True, exist_ok=True)
        target = inside(root, f"{folder}/{name}")
        number = 2
        while target.exists():
            target = parent / f"{Path(name).stem}_{number}{Path(name).suffix}"
            number += 1
        return parent / f".upload-{os.getpid()}-{threading.get_ident()}-{now().timestamp()}", target

    def asset_file(self, session: Session, asset_id: int, version: int | None = None) -> tuple[Asset, Path]:
        asset = session.get(Asset, asset_id)
        if asset is None:
            raise not_found("The file")
        root = self.library.root(self.project(session, asset.project_id))
        if version is None or (version == asset.version and not asset.missing_at):
            return asset, existing_file(root, asset.path)
        row = session.scalar(select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.number == version))
        if row is None:
            raise not_found("That version")
        if not row.stored_path or not (root / row.stored_path).is_file():
            raise StudioError("version_not_kept", "The content of this version was not kept.", status=410,
                              hint="Large files that are rewritten in place cannot be preserved.")  # fmt: skip
        return asset, existing_file(root, row.stored_path)

    def restore_version(self, asset_id: int, version: int) -> str:
        """Copies an old version next to the original. Nothing is replaced."""
        with self.db.read() as session:
            asset, source = self.asset_file(session, asset_id, version)
            self.storage.require_workspace(session.get(Project, asset.project_id))
            project_id, relative = asset.project_id, Path(asset.path)
            root = self.library.root(session.get(Project, project_id))
        base = f"{relative.stem}_restored_v{version}"
        target, number = root / relative.with_name(base + relative.suffix), 2
        while target.exists():
            target, number = root / relative.with_name(f"{base}_{number}{relative.suffix}"), number + 1
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        with self.db.write() as session:
            record(session, "file", f"Restored version {version} of {relative} as {target.name}.", project_id=project_id)
        self.library.sync_project(project_id, final=True)
        return str(target.relative_to(root))
