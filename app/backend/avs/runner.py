"""The Claude Execution Manager: queue, locks, processes, monitoring, recovery.

One scheduler thread starts tasks; each running task has its own thread that
follows one Claude process from preparation to validation.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import secrets
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import chains, context, global_library, plans, rules, validation
from .activity import record
from .adapters import connector
from .adapters.registry import Registry
from .claude_cli import INSTALL_HINT, LOGIN_HINT, READ_TOOLS, TOOLS, WEB_TOOLS, ClaudeCli, CliInfo, classify_failure, phase_of, result_text, token_usage
from .config import Env, Layout, Preferences
from .db import Database
from .errors import StudioError
from .events import EventBus
from .library import Library
from .models import (
    Approval,
    Asset,
    Project,
    ProjectFormat,
    Revision,
    Task,
    TaskExecution,
    TaskOutput,
    VideoOutput,
    now,
)  # fmt: skip
from .paths import FORMAT_DIRS, scan, write_atomic
from .policy import Rules
from .sandbox import TaskSandbox, writable_dirs
from .security import redact
from .turns import Turns

log = logging.getLogger("avs.runner")
ACTIVE = ("preparing", "running", "waiting_tool", "waiting_approval", "producing", "rendering", "validating")
FINISHED = ("completed", "planned", "needs_input", "failed", "cancelled")
KILL_AFTER = 10


@dataclass
class Wait:
    """A program that has not started yet, because the user or another program comes first."""

    key: str  # its place in Turns
    kind: str
    reason: str
    since: datetime = field(default_factory=now)


@dataclass
class Running:
    """In-memory state of one running task."""

    task_id: int
    project_id: int
    locks: frozenset[str]
    planning: bool = False
    token: str = field(default_factory=lambda: "avs_" + secrets.token_urlsafe(32))
    process: subprocess.Popen | None = None
    execution_id: int | None = None
    project_dir: Path | None = None
    writable: list[Path] = field(default_factory=list)
    sandbox: TaskSandbox | None = None
    policy: Rules | None = None
    extra_read: list[Path] = field(default_factory=list)
    cancel: threading.Event = field(default_factory=threading.Event)
    shutdown: bool = False
    status: tuple[str, str] = ("preparing", "")
    shown: tuple[str, str] = ("preparing", "")  # differs from `status` while something waits
    waits: dict[int | str, Wait] = field(default_factory=dict)  # by approval, or by key if nobody has to be asked
    last_output: float = field(default_factory=time.monotonic)
    log_file: Path | None = None
    log_lock: threading.Lock = field(default_factory=threading.Lock)
    log_lines: int = 0
    session_id: str | None = None
    api_error: str | None = None
    connector: str = ""  # how the names of its Fish Audio tools begin
    approved_scripts: set[str] = field(default_factory=set)
    open_tools: set[str] = field(default_factory=set)
    commands: dict[str, float] = field(default_factory=dict)  # running shell commands, and when they began


class Failure(Exception):
    def __init__(self, code: str, message: str, hint: str = "", *, recoverable: bool = True, transient: bool = False):
        super().__init__(message)
        self.code, self.message, self.hint, self.recoverable, self.transient = code, message, hint, recoverable, transient


def locks_for(target: str, scope: str) -> frozenset[str]:
    """Whole-project tasks take everything; a single-format task only takes its own format folder."""
    return frozenset({target}) if scope == "format" and target != "both" else frozenset({"shared", "long", "short"})


def cpus_for(percent: int) -> list[int]:
    """The processor cores that tasks may use. All tasks get the same ones, so together they stay within the limit."""
    cores = sorted(os.sched_getaffinity(0))
    return cores[: max(1, len(cores) * percent // 100)]


def process_started(pid: int) -> str | None:
    """Start time from /proc, which tells a process apart from a later one with the same id."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


class Runner:
    def __init__(
        self, env: Env, layout: Layout, db: Database, bus: EventBus, library: Library, registry: Registry, cli: ClaudeCli,
        preferences: Callable[[], Preferences],
    ) -> None:  # fmt: skip
        self.env, self.layout, self.db, self.bus = env, layout, db, bus
        self.library, self.registry, self.cli, self.preferences = library, registry, cli, preferences
        self.running: dict[int, Running] = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._scheduler: threading.Thread | None = None
        self._threads: dict[int, threading.Thread] = {}
        self.usage_limits: dict | None = None
        self.turns = Turns()
        # Task ids repeat between installations, so the process marker also names this data folder.
        self._installation = hashlib.sha256(str(layout.root.resolve()).encode()).hexdigest()[:12]
        library.owner_of = self.owner_of
        # Set by the studio: starts the next step of a plan, in the same write that completes this one.
        self.on_completed: Callable[[Session, Task], None] = lambda session, task: None

    # ---- lifecycle ----

    def start(self) -> None:
        self.recover()
        self._scheduler = threading.Thread(target=self._schedule, name="scheduler", daemon=True)
        self._scheduler.start()

    def stop(self) -> None:
        """Graceful shutdown: stop the processes and mark their tasks so that they can be continued."""
        self._stopping.set()
        self._wake.set()
        if self._scheduler:
            self._scheduler.join(timeout=10)
        with self._lock:
            active = list(self.running.values())
        for run in active:
            run.shutdown = True
            run.cancel.set()
        for thread in list(self._threads.values()):
            thread.join(timeout=KILL_AFTER + 10)

    def wake(self) -> None:
        self._wake.set()

    def recover(self) -> None:
        """After a crash: end leftover processes, and mark their tasks as interrupted instead of guessing."""
        resume = self.preferences().resume_interrupted
        with self.db.read() as session:
            stale = list(session.scalars(select(Task).where(Task.status.in_(ACTIVE))))
            executions = {t.id: session.scalar(select(TaskExecution).where(TaskExecution.task_id == t.id).order_by(TaskExecution.id.desc())) for t in stale}
        for task in stale:
            execution = executions[task.id]
            if execution and execution.pid and execution.pid_started and process_started(execution.pid) == execution.pid_started:
                self._signal_group(execution.pid, signal.SIGKILL)
            self.kill_marked(task.id)
        with self.db.write() as session:
            session.execute(update(Approval).where(Approval.status == "pending").values(status="expired", decided_at=now()))
            for row in stale:
                task = session.get(Task, row.id)
                execution = executions[row.id] and session.get(TaskExecution, executions[row.id].id)
                if execution and execution.status == "running":
                    execution.status, execution.ended_at = "interrupted", now()
                task.finished_at = now()
                task.status, task.error_code, task.recoverable = "failed", "interrupted", True
                task.error_message = "AI Video Studio stopped while this task was running."
                task.error_hint = "Use Continue to pick up where it stopped."
                if resume and task.auto_retries < 3:
                    task.status, task.auto_retries, task.finished_at = "queued", task.auto_retries + 1, None
                    task.next_mode = "resume" if task.session_id else "fresh"
                record(session, "task", f"Task {task.id} was interrupted.", level="warning", project_id=task.project_id, task_id=task.id)
                self._format_status(session, task)
        for row in stale:
            self.library.sync_project(row.project_id, final=True)

    # ---- queue ----

    def _schedule(self) -> None:
        while not self._stopping.is_set():
            try:
                self._start_ready()
            except Exception:
                log.exception("scheduler error")
            self._wake.wait(timeout=2)
            self._wake.clear()

    def _start_ready(self) -> None:
        limit = self.preferences().max_concurrent_tasks
        with self.db.read() as session:
            waiting = list(session.scalars(select(Task).where(Task.status == "queued").order_by(Task.id)))
        # Only this thread adds runs, so the lock is held briefly and never while waiting for the database:
        # the library asks for the owner of a file (which needs the lock) inside a write transaction.
        with self._lock:
            active = list(self.running.values())
        taken: dict[int, set[str]] = {}
        for run in active:
            taken.setdefault(run.project_id, set()).update(run.locks)
        for task in waiting:
            if len(self.running) >= limit or self._stopping.is_set():
                return
            locks = locks_for(task.target_format, task.scope)
            busy = taken.setdefault(task.project_id, set())
            # An earlier task that must wait also holds back later ones, so order is kept.
            blocked = bool(busy & locks) or (task.not_before is not None and task.not_before > now())
            busy |= locks
            if blocked:
                continue
            run = Running(task.id, task.project_id, locks, task.planning)
            thread = threading.Thread(target=self._run, args=(run,), name=f"task-{task.id}", daemon=True)
            with self._lock:  # before the claim, so that a cancellation always finds the run
                self.running[task.id], self._threads[task.id] = run, thread
            claimed = False
            try:
                claimed = self._claim(task.id)
            finally:
                if not claimed:
                    with self._lock:
                        self.running.pop(task.id, None)
                        self._threads.pop(task.id, None)
            if claimed:
                thread.start()

    def _claim(self, task_id: int) -> bool:
        """The conditional update makes it impossible to start one queued task twice."""
        with self.db.write() as session:
            done = session.execute(
                update(Task).where(Task.id == task_id, Task.status == "queued", Task.cancel_requested.is_(False)).values(
                    status="preparing", status_detail="Reading rules and project files", started_at=now(), finished_at=None,
                    attempts=Task.attempts + 1, error_code=None, error_message=None, error_hint=None, recoverable=False,
                    outcome=None, result=None, checks=None, not_before=None,
                )
            )  # fmt: skip
            return done.rowcount == 1

    def queue_reason(self, session: Session, task: Task) -> str:
        """Why a queued task has not started."""
        if task.not_before and task.not_before > now():
            return "Waiting before the automatic retry"
        with self._lock:
            runs = list(self.running.values())
        locks = locks_for(task.target_format, task.scope)
        for run in runs:
            if run.project_id == task.project_id and run.locks & locks:
                return f"Waiting for task {run.task_id}, which is changing the same files"
        earlier = select(Task).where(Task.status == "queued", Task.project_id == task.project_id, Task.id < task.id)
        for other in session.scalars(earlier.order_by(Task.id)):
            if locks_for(other.target_format, other.scope) & locks:
                return f"Waiting for task {other.id}, which was submitted first"
        return "Waiting for a free slot" if len(runs) >= self.preferences().max_concurrent_tasks else "Starting shortly"

    def cancel(self, task_id: int) -> None:
        with self.db.write() as session:
            task = session.get(Task, task_id)
            if task.status in FINISHED:
                raise StudioError("not_running", "This task has already ended.", status=409)
            task.cancel_requested = True
            if task.plan_task_id:
                session.get(Task, task.plan_task_id).plan_until = None  # the later steps wait for the user again
            if task.status == "queued":
                task.status, task.finished_at = "cancelled", now()
                record(session, "task", f"Task {task.id} cancelled before it started.", project_id=task.project_id, task_id=task.id)
                self._format_status(session, task)
            else:
                task.status_detail = "Stopping"
        if run := self.running.get(task_id):
            run.cancel.set()
        self._announce(task_id)

    def owner_of(self, project_id: int, path: str) -> int | None:
        with self._lock:
            for run in self.running.values():
                if run.project_id == project_id and run.project_dir:
                    full = run.project_dir / path
                    if any(full.is_relative_to(w) for w in run.writable):
                        return run.task_id
        return None

    def is_live(self, run: Running) -> bool:
        return self.running.get(run.task_id) is run and not run.cancel.is_set()

    def by_token(self, token: str) -> Running | None:
        with self._lock:
            return next((r for r in self.running.values() if secrets.compare_digest(r.token.encode(), token.encode())), None)

    # ---- one task ----

    def _run(self, run: Running) -> None:
        self._announce(run.task_id)
        failure: Failure | None = None
        try:
            self._attempt(run)
        except Failure as error:
            failure = error
        except StudioError as error:
            failure = Failure(error.code, error.message, error.hint or "")
        except Exception as error:
            log.exception("task %s failed unexpectedly", run.task_id)
            failure = Failure("internal_error", f"AI Video Studio had an internal error: {type(error).__name__}: {error}",
                              "See the server log. The task can be retried.")  # fmt: skip
        try:
            if failure:
                self._fail(run, failure)
        except Exception:
            log.exception("could not record the failure of task %s", run.task_id)
        finally:
            self.turns.release_task(run.task_id)
            with self._lock:
                self.running.pop(run.task_id, None)
                self._threads.pop(run.task_id, None)
            self._write_state(run.project_id)
            self._announce(run.task_id)
            self.wake()

    def usable_cli(self) -> CliInfo:
        info = self.cli.inspect(max_age=60)
        if not info.path:
            raise Failure("claude_missing", "Claude Code is not installed on this computer.", INSTALL_HINT)
        if info.missing:
            raise Failure("claude_incompatible", f"This Claude Code version lacks: {', '.join(info.missing)}.",
                          "Update it with `claude update`.")  # fmt: skip
        if not info.signed_in:
            raise Failure("not_signed_in", info.problem or "Claude Code is not signed in.", LOGIN_HINT)
        return info

    def _attempt(self, run: Running) -> None:
        preferences = self.preferences()
        info = self.usable_cli()
        self._log(run, "phase", "Preparing: reading rules, project files and tools")
        self.library.sync_project(run.project_id, final=True)
        tools = self.registry.guide()
        run.connector = self.registry.connector()
        with self.db.write() as session:
            task = session.get(Task, run.task_id)
            project = session.get(Project, run.project_id)
            run.project_dir = self.library.root(project)
            if not run.project_dir.is_dir():
                raise Failure("folder_missing", f"The project folder {run.project_dir} does not exist.", "Restore the folder, then retry.")
            current_rules = rules.for_task(session, self.layout, project)
            task.rule_versions = {item.name: version.number for item, version in current_rules}
            run.writable = [] if run.planning else writable_dirs(run.project_dir, task.target_format, task.scope)
            resume = task.session_id if task.next_mode == "resume" and task.session_id else None
            attempt, mode, target, scope = task.attempts, "resume" if resume else "fresh", task.target_format, task.scope
            prompt = self._prompt(session, project, task, resume)
            self._format_status(session, task, "in_production")
        for folder in run.writable:
            folder.mkdir(parents=True, exist_ok=True)

        folder = self.layout.task_data / f"task-{run.task_id:06d}" / f"attempt-{attempt}"
        # A continued session knows its files in the temporary folder by their full path, so it keeps that folder.
        earlier = (folder.with_name(f"attempt-{n}") / "tmp" for n in range(attempt - 1, 0, -1)) if resume else ()
        kept = next((path for path in earlier if path.is_dir()), None)
        run.sandbox = TaskSandbox(self.env, self.layout, folder, run.project_dir, run.writable, preferences.extra_readonly_paths,
                                  tmp=kept, command_minutes=preferences.command_timeout_minutes)  # fmt: skip
        shared = [self.layout.global_rules.resolve(), self.layout.global_library.resolve()]
        run.extra_read = run.sandbox.extra + shared
        run.policy = Rules(run.project_dir.resolve(), run.sandbox.tmp.resolve(), preferences.confirm_deletes, preferences.confirm_installs,
                           preferences.allow_web)  # fmt: skip
        names = [str(w.relative_to(run.project_dir)) for w in run.writable]
        system = run.sandbox.control / "system_prompt.md"
        cpus = cpus_for(preferences.cpu_percent)
        library = global_library.guide(self.layout)
        system.write_text(context.system_prompt(current_rules, tools, names, len(cpus), library, preferences.command_timeout_minutes, run.planning), "utf-8")
        if not run.planning:
            prompt += context.folders_note(names, kept=kept is not None)
        prompt += context.opened_note(run.sandbox.extra)
        (run.sandbox.control / "prompt.md").write_text(prompt, "utf-8")
        environment = run.sandbox.prepare(
            info.path,
            {
                "AVS_TASK_ID": self.marker(run.task_id),
                "AVS_TASK_TOKEN": run.token,
                "AVS_PROJECT_DIR": str(run.project_dir),
                "AVS_AGENT_URL": f"http://127.0.0.1:{self.env.port}/api/agent",
            },
        )
        tools = (*(READ_TOOLS if run.planning else TOOLS), *(WEB_TOOLS if preferences.allow_web else ()))
        if run.connector:  # otherwise Claude Code begins without waiting for the server
            environment |= {"MCP_CONNECTION_NONBLOCKING": "0", "MCP_CONNECT_TIMEOUT_MS": "20000"}
        settings = run.sandbox.settings(
            preferences.approval_timeout_minutes, tools=(*tools, *(run.connector + name for name in connector.TOOLS if run.connector)),
            matcher="Bash|Edit|Write|Read|WebFetch", server=connector.HOST if run.connector else "",
        )  # fmt: skip
        command = self.cli.command(
            info, settings=settings, system_prompt=system, schema=context.PLAN_SCHEMA if run.planning else context.RESULT_SCHEMA, resume=resume,
            model=preferences.model, effort=preferences.effort, budget=preferences.max_budget_usd, tools=tools,
            readable=[run.policy.tmp, *run.extra_read], connector=bool(run.connector),
        )  # fmt: skip
        log_name = f"logs/task-{run.task_id:06d}-attempt-{attempt}.jsonl"
        if run.cancel.is_set():
            raise Failure("cancelled", "Cancelled.")

        before = scan(run.project_dir)
        started = now()
        process = subprocess.Popen(
            run.sandbox.wrap(command), cwd=run.project_dir, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=(folder / "stderr.txt").open("wb"), start_new_session=True,
        )  # fmt: skip
        try:
            os.sched_setaffinity(process.pid, cpus)  # everything it starts inherits this
        except OSError as error:  # it ended at once; what follows reports that
            log.warning("could not limit the processor use of task %s: %s", run.task_id, error)
        run.process = process
        with self.db.write() as session:
            execution = TaskExecution(
                task_id=run.task_id, attempt=attempt, mode=mode, pid=process.pid, pid_started=process_started(process.pid),
                cli_version=info.version, command=self._shown(command), log_path=log_name, started_at=started,
            )  # fmt: skip
            session.add(execution)
            session.flush()
            run.execution_id = execution.id
            record(session, "task", f"Task {run.task_id} started (attempt {attempt}, {'continued' if resume else 'new'} session).",
                   project_id=run.project_id, task_id=run.task_id, pid=process.pid, sandboxed=run.sandbox.enabled)  # fmt: skip
        self._log(run, "phase", f"Claude Code {info.version} started" + (" and continues the earlier session" if resume else ""))
        final, stopped = None, None
        try:
            final, stopped = self._follow(run, process, prompt, preferences, folder)
        finally:
            exit_code = self._end(run, process)
            stderr = redact((folder / "stderr.txt").read_text("utf-8", errors="replace")[-4000:]).strip()
            self._set_status(run, "validating", "Checking files and results")
            self.library.sync_project(run.project_id, final=True)
            self._record_outputs(run, before, target, scope)
            self._close_execution(run, exit_code, stderr, final, stopped)
        if stopped:
            raise stopped
        self._judge(run, final, exit_code, stderr, started)

    def _prompt(self, session: Session, project: Project, task: Task, resume: str | None) -> str:
        steps = ""
        if task.plan_task_id and (plan := session.get(Task, task.plan_task_id)):
            steps = context.plan_text(plan, task.plan_step, plans.original_request(session, plan))
        elif task.planning and task.parent_task_id and not resume:
            steps = f"## What the user asked for before\n\n{plans.original_request(session, session.get(Task, task.parent_task_id))}"
        last = session.scalar(select(TaskExecution).where(TaskExecution.task_id == task.id).order_by(TaskExecution.id.desc()).limit(1))
        if resume and task.answers and (last is None or last.attempt <= task.answers[-1]["attempt"]):
            return context.answer_prompt(task)  # Claude has not seen this answer yet
        if resume and task.error_message is None and task.attempts == 1:
            if task.parent_task_id:
                return context.reply_prompt(task)
            if steps:
                return context.step_prompt(task, steps)
        if resume:
            return context.resume_prompt(task, (last and last.stderr_tail) or "the run was stopped or failed")
        revision = session.scalar(select(Revision).where(Revision.task_id == task.id))
        return context.task_prompt(task, self.project_state(session, project, before=task.id), revision.affected_files if revision else [], steps)

    @staticmethod
    def project_state(session: Session, project: Project, before: int | None = None) -> list[str]:
        """What Claude is told about a project; `before` leaves out that task and later ones."""
        assets = list(session.scalars(select(Asset).where(Asset.project_id == project.id, Asset.missing_at.is_(None)).order_by(Asset.path)))
        listed = [a for a in assets if not a.path.startswith(("references/", "revisions/", "logs/")) and "/" in a.path]
        references = [a.path for a in assets if a.path.startswith("references/")]
        videos = list(session.scalars(select(VideoOutput).where(VideoOutput.project_id == project.id).order_by(VideoOutput.id.desc()).limit(12)))
        query = select(Task).where(Task.project_id == project.id).order_by(Task.id.desc()).limit(8)
        history = list(session.scalars(query.where(Task.id < before) if before else query))
        return context.project_state(project, listed, videos, history, references)

    @staticmethod
    def _shown(command: list[str]) -> list[str]:
        """The command for the task page. The long result schema is left out."""
        return ["…" if len(c) > 300 else c for c in command]

    def _follow(self, run: Running, process: subprocess.Popen, prompt: str, preferences: Preferences, folder: Path):
        """Read the event stream until the process ends, watching for cancellation and timeouts."""
        lines: queue.Queue[bytes | None] = queue.Queue()

        def feed() -> None:
            try:
                process.stdin.write(prompt.encode())
                process.stdin.close()
            except OSError:
                pass  # it ended early; the exit code tells the story

        def read() -> None:
            with (folder / "stream.jsonl").open("wb") as raw:
                for line in process.stdout:
                    raw.write(redact(line.decode("utf-8", errors="replace")).encode())
                    raw.flush()
                    lines.put(line)
            lines.put(None)

        threading.Thread(target=feed, daemon=True).start()
        threading.Thread(target=read, daemon=True).start()
        self._set_status(run, "running", "Claude is working")
        deadline = time.monotonic() + preferences.task_timeout_minutes * 60
        idle = preferences.idle_timeout_minutes * 60
        # Claude Code ends a command at its own limit. Should it fail to, the task must not wait forever.
        overdue = (preferences.command_timeout_minutes + preferences.approval_timeout_minutes + 10) * 60
        previous = time.monotonic()
        run.last_output = time.monotonic()
        final = None
        while True:
            try:
                line = lines.get(timeout=0.5)
                if line is None:
                    return final, None
                run.last_output = time.monotonic()
                final = self._event(run, line) or final
            except queue.Empty:
                if process.poll() is not None and lines.empty() and time.monotonic() - run.last_output > 5:
                    return final, None  # a leftover child keeps the pipe open
            moment = time.monotonic()
            if run.cancel.is_set():
                if run.shutdown:
                    return final, Failure("interrupted", "AI Video Studio was closed while this task was running.",
                                          "Use Continue to pick up where it stopped.")  # fmt: skip
                return final, Failure("cancelled", "Cancelled.")
            if run.waits or any(moment - began < overdue for began in list(run.commands.values())):
                # Renders and waiting for the user or another task do not count as working time.
                run.last_output = moment
                deadline += moment - previous
            previous = moment
            if moment > deadline:
                return final, Failure("timeout", f"The task was stopped after {preferences.task_timeout_minutes} minutes of work, not counting its commands.",
                                      "Use Continue, or raise the time limit in Settings.")  # fmt: skip
            if moment - run.last_output > idle:
                return final, Failure("idle_timeout", f"Claude gave no sign of activity for {preferences.idle_timeout_minutes} minutes.",
                                      "Use Continue, or raise the limit in Settings.")  # fmt: skip

    def _event(self, run: Running, line: bytes) -> dict | None:
        """Translate one stream event into log entries and the real execution phase."""
        try:
            event = json.loads(line)
        except ValueError:
            text = line.decode("utf-8", errors="replace").strip()
            if text:
                self._log(run, "output", text)
            return None
        kind, sub = event.get("type"), event.get("subtype")
        nested = bool(event.get("parent_tool_use_id"))
        if kind == "system" and sub == "init":
            run.session_id = event.get("session_id")
            with self.db.write() as session:
                execution = session.get(TaskExecution, run.execution_id)
                execution.session_id, execution.model = run.session_id, event.get("model")
                session.get(Task, run.task_id).session_id = run.session_id
            self._log(run, "phase", f"Session ready, model {event.get('model')}")
            servers = {connector.tool_prefix(s["name"]): s.get("status") for s in event.get("mcp_servers") or []}
            if run.connector and servers.get(run.connector) != "connected":
                self._log(run, "warning", "The Fish Audio connection did not answer when Claude Code started")
        elif kind == "system" and sub == "api_retry":
            run.api_error = event.get("error")
            self._log(run, "warning", f"Claude service problem ({event.get('error')}), trying again")
        elif kind == "system" and sub == "permission_denied":
            self._log(run, "warning", f"{event.get('tool_name')} refused: {event.get('message') or event.get('decision_reason')}")
        elif kind == "rate_limit_event":
            self.usage_limits = {"at": now().isoformat(), **(event.get("rate_limit_info") or {})}
        elif kind == "assistant":
            run.api_error = None if not event.get("error") else event["error"]
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "text" and block["text"].strip():
                    self._log(run, "message", block["text"])
                elif block.get("type") == "tool_use" and block["name"] != "StructuredOutput":
                    status, note = phase_of(block["name"], block.get("input", {}))
                    if not nested:
                        run.open_tools.add(block["id"])
                        if block["name"] == "Bash":
                            run.commands[block["id"]] = time.monotonic()
                        self._set_status(run, status, note)
                    self._log(run, "tool", note, tool=block["name"], detail=self._detail(block["name"], block.get("input", {})))
        elif kind == "user":
            content = event.get("message", {}).get("content", [])
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_result":
                    run.open_tools.discard(block.get("tool_use_id"))
                    run.commands.pop(block.get("tool_use_id"), None)
                    self.turns.release(self.command_key(run, block.get("tool_use_id")))
                    text = result_text(block.get("content"))
                    if text and text != "Structured output provided successfully":
                        self._log(run, "error" if block.get("is_error") else "result", text)
            if not run.open_tools and not nested:
                self._set_status(run, "running", "Claude is working")
        elif kind == "result":
            return event
        return None

    @staticmethod
    def _detail(tool: str, data: dict) -> str:
        if tool == "Bash":
            return str(data.get("command", ""))
        if tool == "Write":
            return str(data.get("content", ""))
        if tool == "Edit":
            return f"- {data.get('old_string', '')}\n+ {data.get('new_string', '')}"
        return json.dumps(data, indent=1, ensure_ascii=False) if tool.startswith("mcp__") else ""

    # ---- ending ----

    @staticmethod
    def _signal_group(pid: int, number: int) -> None:
        try:
            os.killpg(pid, number)
        except (ProcessLookupError, PermissionError):
            pass

    def _end(self, run: Running, process: subprocess.Popen) -> int | None:
        if process.poll() is None:
            self._signal_group(process.pid, signal.SIGTERM)  # documented: Claude Code then ends its own commands
            try:
                process.wait(timeout=KILL_AFTER)
            except subprocess.TimeoutExpired:
                self._signal_group(process.pid, signal.SIGKILL)
                process.wait(timeout=KILL_AFTER)
        self.kill_marked(run.task_id)
        return process.returncode

    def marker(self, task_id: int | str) -> str:
        return f"{self._installation}-{task_id}"

    def kill_marked(self, task_id: int | str) -> None:
        """End anything the task left behind, wherever it moved in the process tree. Found by its environment."""
        marker = f"AVS_TASK_ID={self.marker(task_id)}".encode()
        if not os.path.isdir("/proc"):
            return
        for _ in range(3):
            found = False
            for name in filter(str.isdigit, os.listdir("/proc")):
                try:
                    if marker in Path(f"/proc/{name}/environ").read_bytes().split(b"\0"):
                        os.kill(int(name), signal.SIGKILL)
                        found = True
                except OSError:
                    continue
            if not found:
                return
            time.sleep(0.1)

    def _record_outputs(self, run: Running, before: dict, target: str, scope: str) -> None:
        """The difference on disk is the record of what the task did, independent of its own report."""
        after = scan(run.project_dir)
        own = tuple(f"{w.relative_to(run.project_dir)}/" for w in run.writable)
        changes = [
            {"path": p, "change": "created" if p not in before else "modified", "size": after[p][0]}
            for p in after
            if p.startswith(own) and before.get(p) != after[p]
        ]
        changes += [{"path": p, "change": "deleted", "size": None} for p in before if p.startswith(own) and p not in after]
        with self.db.write() as session:
            ids = dict(session.execute(select(Asset.path, Asset.id).where(Asset.project_id == run.project_id)).all())
            existing = {o.path: o for o in session.scalars(select(TaskOutput).where(TaskOutput.task_id == run.task_id))}
            for c in changes:
                if output := existing.get(c["path"]):
                    # Across attempts, a file that this task created stays "created" when it is changed again.
                    output.size = c["size"]
                    if not (output.change == "created" and c["change"] == "modified"):
                        output.change = c["change"]
                else:
                    session.add(TaskOutput(task_id=run.task_id, asset_id=ids.get(c["path"]), **c))

    def _close_execution(self, run: Running, exit_code, stderr: str, final: dict | None, stopped: Failure | None) -> None:
        with self.db.write() as session:
            execution = session.get(TaskExecution, run.execution_id)
            execution.exit_code, execution.stderr_tail, execution.ended_at = exit_code, stderr or None, now()
            ok = exit_code == 0 and final is not None and not final.get("is_error")
            execution.status = stopped.code if stopped else ("finished" if ok else "failed")
            if final:
                execution.cost_usd, execution.turns = final.get("total_cost_usd"), final.get("num_turns")
                execution.usage = token_usage(final)
            session.execute(
                update(Approval).where(Approval.task_id == run.task_id, Approval.status == "pending").values(
                    status="expired", decided_at=now()
                )
            )  # fmt: skip
        self.bus.publish("approvals")

    def _judge(self, run: Running, final: dict | None, exit_code, stderr: str, started) -> None:
        """Turn exit code, result report and independent checks into one honest status."""
        if final is None or final.get("is_error") or exit_code != 0:
            said = redact(str((final or {}).get("result") or "")) or stderr or f"Claude Code ended with exit code {exit_code}."
            if final and str(final.get("subtype", "")).startswith("error_max_budget"):
                raise Failure("budget_reached", "The spending limit for one task was reached.", "Raise the limit in Settings, then use Continue.")
            if exit_code == 125 and "sandbox:" in stderr:
                raise Failure("sandbox_failed", f"The protected environment could not be set up: {stderr[-500:]}",
                              "Open Settings > Diagnostics.", recoverable=False)  # fmt: skip
            code, hint, transient, message = classify_failure(said, run.api_error)
            if code == "not_signed_in":
                self.cli.forget()
            raise Failure(code, f"{message} It said: {said[-1000:]}", hint, transient=transient)

        report = final.get("structured_output")
        with self.db.read() as session:
            project = session.get(Project, run.project_id)
            formats = {f.kind: f for f in project.formats}
            videos = list(session.scalars(select(VideoOutput).where(VideoOutput.task_id == run.task_id, VideoOutput.created_at >= started)))
            checks = validation.check_result(run.project_dir, report, videos, formats, planning=run.planning)
        failed = [c for c in checks if not c["ok"]]
        outcome = (report or {}).get("outcome")
        conflicts = (report or {}).get("rule_conflicts") or []
        if failed or outcome in (None, "failed"):
            status = "failed"
        elif outcome in ("partial", "needs_confirmation") or conflicts:
            status = "needs_input"
        else:
            status = "planned" if run.planning else "completed"
        if status != "failed":
            self._share_sounds(run, project)  # before the next step of a plan can start, so that it finds them
        with self.db.write() as session:
            task = session.get(Task, run.task_id)
            task.result, task.checks, task.outcome, task.status = report, checks, outcome, status
            task.status_detail, task.finished_at, task.next_mode = "", now(), "fresh"
            if failed:
                task.error_code, task.recoverable = "checks_failed", True
                task.error_message = "The result did not pass the checks: " + "; ".join(f"{c['name']}: {c['detail']}" for c in failed)
                task.error_hint = "Use Continue to let Claude repair it."
            elif status == "failed":
                task.error_code, task.recoverable = "reported_failure", True
                task.error_message = report["summary"]
                task.error_hint = "Read the summary, then retry or change the instruction."
            self._finish(session, task)
            if status == "completed":
                self.on_completed(session, task)
        self._log(run, "phase" if status in ("completed", "planned") else "warning", {
            "completed": "Task completed", "planned": "The plan is ready. Nothing is made until you start a step",
            "needs_input": "Task ended and needs your decision",
            "failed": "Task failed: " + (task.error_message or ""),
        }[status])  # fmt: skip

    def _share_sounds(self, run: Running, project: Project) -> None:
        """Music and sound effects of all attempts go to the global library, so that no project has to make them again."""
        try:
            with self.db.read() as session:
                made = select(TaskOutput.path).where(TaskOutput.task_id == run.task_id, TaskOutput.change != "deleted")
                paths = [p for p in session.scalars(made) if (run.project_dir / p).is_file()]
            added = global_library.collect_sounds(self.layout, project.name, run.project_dir, paths)
            if not added:
                return
            with self.db.write() as session:
                for path in added:
                    record(session, "file", f"Added to the global library: {path}", project_id=run.project_id, task_id=run.task_id)
            self._log(run, "phase", f"Added to the global library: {', '.join(added)}")
            self.bus.publish(global_library.NAME)
        except Exception as error:  # the work of the task itself is not affected
            log.exception("could not share the sounds of task %s", run.task_id)
            self._log(run, "warning", redact(f"Sounds could not be added to the global library: {error}"))

    def _fail(self, run: Running, failure: Failure) -> None:
        cancelled = failure.code == "cancelled"
        preferences = self.preferences()
        with self.db.write() as session:
            task = session.get(Task, run.task_id)
            retry = failure.transient and task.auto_retries < preferences.auto_retry_transient
            task.status = "queued" if retry else "cancelled" if cancelled else "failed"
            task.status_detail = "" if not retry else "Will try again automatically"
            task.finished_at = None if retry else now()
            task.next_mode = "resume" if task.session_id else "fresh"
            task.recoverable = failure.recoverable
            if not cancelled:
                task.error_code, task.error_message, task.error_hint = failure.code, redact(failure.message), failure.hint
            if retry:
                task.auto_retries += 1
                task.not_before = now() + timedelta(seconds=60 * task.auto_retries)
            self._finish(session, task)
        self._log(run, "warning" if cancelled else "error", "Task cancelled" if cancelled else f"Task failed: {failure.message}")

    def _finish(self, session: Session, task: Task) -> None:
        revision = session.scalar(select(Revision).where(Revision.task_id == task.id))
        if revision and task.status in FINISHED:
            # All attempts together: a question and its answer are part of the same revision.
            changes = [{"path": o.path, "change": o.change, "size": o.size} for o in task.outputs]
            videos = session.scalars(select(VideoOutput).where(VideoOutput.task_id == task.id).order_by(VideoOutput.id))
            revision.changed_files, revision.finished_at = changes, now()
            revision.new_videos = [{"id": v.id, "format": v.format, "kind": v.kind, "version": v.version} for v in videos]
            revision.summary = (task.result or {}).get("summary") or task.error_message or ""
            project = session.get(Project, task.project_id)
            document = {
                "revision": chains.revision_number(session, revision), "task": task.id, "type": revision.kind, "target": revision.target_format,
                "status": task.status,
                "instruction": task.instruction, "answers": [{"message": a["message"], "at": a["at"]} for a in task.answers or []],
                "scope": (task.result or {}).get("scope", ""), "summary": revision.summary,
                "based_on": revision.base_videos, "new_videos": revision.new_videos, "changed_files": changes,
                "rule_versions": task.rule_versions, "finished_at": now().isoformat(),
            }  # fmt: skip
            write_atomic(self.library.root(project) / "revisions" / f"revision-{revision.number:03d}.json",
                         json.dumps(document, indent=2, ensure_ascii=False) + "\n")  # fmt: skip
        level = {"completed": "info", "planned": "info", "failed": "error"}.get(task.status, "warning")
        words = {"needs_input": "needs your decision", "planned": "has a plan that waits for you", "queued": "will be tried again"}.get(
            task.status, task.status
        )
        record(session, "task", f"Task {task.id} {words}." + (f" {task.error_message}" if task.error_message else ""), level=level,
               project_id=task.project_id, task_id=task.id)  # fmt: skip
        self._format_status(session, task)

    def _format_status(self, session: Session, task: Task, status: str | None = None) -> None:
        for kind in FORMAT_DIRS:
            if task.target_format not in (kind, "both"):
                continue
            row = session.scalar(select(ProjectFormat).where(ProjectFormat.project_id == task.project_id, ProjectFormat.kind == kind))
            if row is None:
                continue
            session.flush()
            value = status
            if value is None:
                has_final = session.scalar(
                    select(func.count()).select_from(VideoOutput).where(
                        VideoOutput.project_id == task.project_id, VideoOutput.format == kind, VideoOutput.kind == "final"
                    )
                )  # fmt: skip
                ended = {"failed": "failed", "needs_input": "needs_input", "planned": "planned"}
                value = ended.get(task.status) or ("ready" if has_final else "in_progress" if task.status == "completed" else "not_started")
            row.status, row.status_task_id = value, task.id

    # ---- reporting ----

    def _set_status(self, run: Running, status: str, detail: str) -> None:
        detail = redact(detail)
        run.status = (status, detail)
        self.show_status(run)

    def show_status(self, run: Running) -> None:
        """What the user sees: the work, unless it stands still because something waits."""
        status = run.status
        if waits := list(run.waits.values()):
            if not self.preferences().auto_approve:
                status = ("waiting_approval", waits[-1].reason)
            elif not self.turns.active(run.task_id):
                status = ("waiting_tool", "Waiting for another program to finish")
        if status != run.shown:
            run.shown = status
            self._store_status(run, *status)

    def _store_status(self, run: Running, status: str, detail: str) -> None:
        with self.db.write() as session:
            session.execute(update(Task).where(Task.id == run.task_id).values(status=status, status_detail=detail))
        self._announce(run.task_id)

    @staticmethod
    def command_key(run: Running, tool_use_id: str | None) -> str:
        return f"command:{run.task_id}:{tool_use_id}"

    def approval_started(self, run: Running, approval_id: int, wait: Wait) -> None:
        run.waits[approval_id] = wait
        if not self.preferences().auto_approve:
            self.show_status(run)
            self._log(run, "warning", f"Waiting for your approval: {wait.reason}")
        self.bus.publish("approvals")

    def approval_ended(self, run: Running, approval_id: int, status: str) -> None:
        if run.waits.pop(approval_id, None) is None:
            return
        self.show_status(run)
        self._log(run, "phase", "Approved automatically" if status == "auto" else f"Approval {status}")
        self.bus.publish("approvals")

    def note(self, run: Running, kind: str, text: str) -> None:
        """An entry in the log of a task from another service."""
        self._log(run, kind, text)

    def _log(self, run: Running, kind: str, text: str, **extra) -> None:
        """Append one readable entry to the execution log inside the project."""
        if run.project_dir is None:
            with self.db.read() as session:
                run.project_dir = self.library.root(session.get(Project, run.project_id))
        if run.log_file is None:
            with self.db.read() as session:
                attempt = session.get(Task, run.task_id).attempts
            run.log_file = run.project_dir / "logs" / f"task-{run.task_id:06d}-attempt-{attempt}.jsonl"
        text = redact(text).strip()
        entry = {"at": now().isoformat(), "kind": kind, "text": text[:4000]}
        if len(text) > 4000:
            entry["truncated"] = len(text)
        for key, value in extra.items():
            if value:
                entry[key] = redact(str(value))[:8000]
        with run.log_lock:
            entry["n"] = run.log_lines
            run.log_lines += 1
            try:
                run.log_file.parent.mkdir(parents=True, exist_ok=True)
                with run.log_file.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError as error:
                log.error("cannot write the log of task %s: %s", run.task_id, error)
        self.bus.publish("task_log", task_id=run.task_id)

    def _announce(self, task_id: int) -> None:
        with self.db.read() as session:
            task = session.get(Task, task_id)
            if task:
                self.bus.publish("task", task_id=task.id, project_id=task.project_id, status=task.status)

    def _write_state(self, project_id: int) -> None:
        try:
            write_project_files(self.db, self.library, project_id)
        except Exception:
            log.exception("could not write the state file of project %s", project_id)


def write_project_files(db: Database, library: Library, project_id: int) -> None:
    """PROJECT_INFO.md and production_state.json, written from the database when their content changed."""
    with db.read() as session:
        project = session.get(Project, project_id)
        tasks = list(session.scalars(select(Task).where(Task.project_id == project_id).order_by(Task.id.desc()).limit(10)))
        videos = list(session.scalars(select(VideoOutput).where(VideoOutput.project_id == project_id).order_by(VideoOutput.id.desc())))
        root = library.root(project)
        files = {"PROJECT_INFO.md": context.project_info(project), "production_state.json": context.production_state(project, tasks, videos)}
    if not root.is_dir():
        return
    for name, content in files.items():
        path = root / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(content.encode()).digest():
            write_atomic(path, content)
