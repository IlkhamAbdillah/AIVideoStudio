"""Conversations about a project, or about new projects and the global rules. Claude reads and answers here; it never
produces anything.

Three things keep it that way: Claude gets no tool that writes or runs commands, the hook allows reading in the
project only, and the kernel gives the process no writable project folder. A global chat has the folder of the global
rules in place of a project. A chat is not a task: it uses no queue
and no lock, so it also works while a video is being made.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import context, global_library, rules
from .claude_cli import READ_TOOLS, WEB_TOOLS, classify_failure, phase_of, token_usage
from .errors import StudioError, conflict, not_found
from .models import Chat, ChatMessage, Project, now
from .policy import Decision, Rules, judge_file, judge_url
from .runner import KILL_AFTER, Failure, Runner
from .sandbox import TaskSandbox
from .security import redact

log = logging.getLogger("avs.chat")
TIME_LIMIT = 15 * 60
PUBLISH_EVERY = 0.4
HISTORY_LIMIT = 20_000  # characters of an earlier conversation that are repeated when its session is gone


class SessionLost(Exception):
    """Claude Code removes old sessions after some weeks."""


@dataclass
class Turn:
    """One answer that is being written."""

    chat_id: int
    project_id: int | None  # None = the global chat
    message_id: int
    token: str = field(default_factory=lambda: "avs_" + secrets.token_urlsafe(32))
    parts: list[str] = field(default_factory=list)
    draft: str = ""
    activity: str = "Starting"
    stop: str | None = None  # cancelled | interrupted
    rules: Rules | None = None
    readable: list[Path] = field(default_factory=list)
    published: float = 0
    api_error: str | None = None
    usage: dict | None = None  # stays unknown when an answer is stopped: Claude Code reports it at the end
    cost: float | None = None

    @property
    def text(self) -> str:
        return redact("\n\n".join(p for p in (*self.parts, self.draft.strip()) if p))


class Chats:
    def __init__(self, runner: Runner, require_workspace: Callable[[Project], None]) -> None:
        self.runner, self.require_workspace = runner, require_workspace
        self.env, self.layout, self.db, self.bus = runner.env, runner.layout, runner.db, runner.bus
        self.running: dict[int, Turn] = {}
        self._threads: dict[int, threading.Thread] = {}
        self._closed = False

    # ---- lifecycle ----

    def start(self) -> None:
        """After a crash: end what is left and say that the answer was interrupted."""
        with self.db.read() as session:
            stale = list(session.scalars(select(ChatMessage.chat_id).where(ChatMessage.status == "running")))
        for chat_id in stale:
            self.runner.kill_marked(f"chat-{chat_id}")
        if stale:
            with self.db.write() as session:
                session.execute(
                    update(ChatMessage).where(ChatMessage.status == "running").values(
                        status="failed", error="AI Video Studio stopped while Claude was answering.", error_hint="Send your message again."
                    )
                )  # fmt: skip

    def stop(self) -> None:
        self._closed = True
        for turn in list(self.running.values()):
            turn.stop = turn.stop or "interrupted"
        for thread in list(self._threads.values()):
            thread.join(timeout=KILL_AFTER + 10)

    def busy(self, project_id: int) -> bool:
        return any(t.project_id == project_id for t in list(self.running.values()))

    # ---- operations ----

    @staticmethod
    def chat(session: Session, chat_id: int) -> Chat:
        chat = session.get(Chat, chat_id)
        if chat is None or (chat.project_id is not None and session.get(Project, chat.project_id).deleted_at):
            raise not_found("The chat")
        return chat

    def list(self, project_id: int | None) -> list[dict]:
        with self.db.read() as session:  # with None, SQLAlchemy asks for IS NULL
            rows = session.scalars(select(Chat).where(Chat.project_id == project_id).order_by(Chat.updated_at.desc()))
            return [self._head(c) for c in rows]

    def _head(self, chat: Chat) -> dict:
        return {"id": chat.id, "project_id": chat.project_id, "title": chat.title, "updated_at": chat.updated_at, "answering": chat.id in self.running}

    def view(self, chat_id: int) -> dict:
        turn = self.running.get(chat_id)  # before the database: an answer that ends in between is then complete there
        with self.db.read() as session:
            chat = self.chat(session, chat_id)
            messages = [
                {"id": m.id, "role": m.role, "text": m.text, "status": m.status, "error": m.error, "error_hint": m.error_hint,
                 "activity": None, "usage": m.usage, "cost_usd": m.cost_usd, "created_at": m.created_at}
                for m in chat.messages
            ]  # fmt: skip
            head = self._head(chat) | {"answering": turn is not None}  # as seen with the messages, not a moment later
        for message in messages:
            if turn and message["id"] == turn.message_id and message["status"] == "running":
                message |= {"text": turn.text, "activity": turn.activity}
        return head | {"messages": messages}

    def send(self, project: Callable[[Session], Project | None], chat_id: int | None, text: str) -> int:
        """Stores the message and starts the answer. Returns the chat's id."""
        turn = None
        try:
            with self.db.write() as session:
                if self._closed:
                    raise conflict("AI Video Studio is closing.")
                owner = project(session)
                project_id = owner.id if owner else None
                if owner:
                    if owner.archived_at:
                        raise conflict("This project is archived.", "Restore it before you continue the chat.")
                    self.require_workspace(owner)
                if chat_id is None:
                    chat = Chat(project_id=project_id, title=re.sub(r"\s+", " ", text)[:80])
                    session.add(chat)
                    session.flush()
                else:
                    chat = self.chat(session, chat_id)
                if chat.id in self.running:
                    raise conflict("Claude is still answering.", "Wait for the answer, or stop it first.", "chat_busy")
                answer = ChatMessage(role="assistant", text="", status="running")
                chat.messages += [ChatMessage(role="user", text=text, status="done"), answer]
                chat.updated_at = now()
                session.flush()
                # Inside the write, so that moving or deleting the project sees either this turn or none.
                turn = Turn(chat.id, project_id, answer.id)
                self.running[chat.id] = turn
        except BaseException:
            if turn:
                self.running.pop(turn.chat_id, None)
            raise
        thread = threading.Thread(target=self._run, args=(turn,), name=f"chat-{turn.chat_id}", daemon=True)
        self._threads[turn.chat_id] = thread
        thread.start()
        self._publish(turn)
        return turn.chat_id

    def cancel(self, chat_id: int) -> None:
        turn = self.running.get(chat_id)
        if turn is None:
            raise conflict("Claude is not answering in this chat.")
        turn.stop = turn.stop or "cancelled"

    def delete(self, chat_id: int) -> None:
        with self.db.write() as session:
            chat = self.chat(session, chat_id)
            if chat_id in self.running:
                raise conflict("Claude is still answering.", "Stop the answer first.", "chat_busy")
            project_id = chat.project_id
            session.delete(chat)
        shutil.rmtree(self._folder(chat_id), ignore_errors=True)
        self.bus.publish("chat", project_id=project_id)

    # ---- permission of single tool calls ----

    def by_token(self, token: str) -> Turn | None:
        return next((t for t in list(self.running.values()) if secrets.compare_digest(t.token.encode(), token.encode())), None)

    @staticmethod
    def judge(turn: Turn, tool: str, data: dict) -> Decision:
        if tool == "WebSearch" and turn.rules.allow_web:
            return Decision("allow")
        if tool == "WebFetch" and turn.rules.allow_web:
            return judge_url(str(data.get("url", "")))
        if tool == "Read":
            return judge_file("Read", str(data.get("file_path", "")), turn.rules, turn.readable, [])
        if tool in ("Glob", "Grep"):
            pattern = str(data.get("pattern" if tool == "Glob" else "glob") or "")
            if pattern.startswith(("/", "~")) or ".." in Path(pattern).parts:
                return Decision("deny", "Search inside the project, with a pattern relative to it.")
            return judge_file("Read", str(data.get("path") or "."), turn.rules, turn.readable, [])
        return Decision("deny", "The chat can only read. Changes are made by a task that the user starts under Instructions.")

    # ---- one answer ----

    def _folder(self, chat_id: int) -> Path:
        return self.layout.task_data / f"chat-{chat_id:06d}"

    def _publish(self, turn: Turn, *, soon: bool = False) -> None:
        if soon and time.monotonic() - turn.published < PUBLISH_EVERY:
            return
        turn.published = time.monotonic()
        self.bus.publish("chat", project_id=turn.project_id, chat_id=turn.chat_id)

    def _run(self, turn: Turn) -> None:
        status, error, hint = "done", None, None
        try:
            try:
                self._answer(turn)
            except SessionLost:
                with self.db.write() as session:
                    session.get(Chat, turn.chat_id).session_id = None
                self._answer(turn)
        except (Failure, StudioError) as problem:
            status, error, hint = "failed", problem.message, problem.hint
            if turn.stop == "cancelled":
                status, error, hint = "cancelled", None, None
        except Exception as problem:
            log.exception("chat %s failed unexpectedly", turn.chat_id)
            status, error, hint = "failed", f"AI Video Studio had an internal error: {type(problem).__name__}", "See the server log."
        try:
            shutil.rmtree(self._folder(turn.chat_id) / "tmp", ignore_errors=True)
            with self.db.write() as session:
                message = session.get(ChatMessage, turn.message_id)
                message.text, message.status, message.error, message.error_hint = turn.text, status, redact(error) if error else None, hint or None
                message.usage, message.cost_usd = turn.usage, turn.cost
                session.get(Chat, turn.chat_id).updated_at = now()
        except Exception:
            log.exception("could not store the answer in chat %s", turn.chat_id)
        finally:
            self.running.pop(turn.chat_id, None)
            self._threads.pop(turn.chat_id, None)
            self._publish(turn)

    def _answer(self, turn: Turn) -> None:
        preferences = self.runner.preferences()
        info = self.runner.usable_cli()
        with self.db.write() as session:  # reading the rules may store a new version of them
            project = session.get(Project, turn.project_id) if turn.project_id is not None else None
            root = self.runner.library.root(project) if project else self.layout.global_rules
            if not root.is_dir():
                raise Failure("folder_missing", f"The folder {root} does not exist.", "Restore the folder, then try again.")
            current, library = rules.for_task(session, self.layout, project), global_library.guide(self.layout)
            if project:
                system = context.chat_prompt(current, self.runner.project_state(session, project), library)
            else:
                query = select(Project).where(Project.deleted_at.is_(None)).order_by(Project.updated_at.desc())
                system = context.global_chat_prompt(current, list(session.scalars(query)), library)
            chat = session.get(Chat, turn.chat_id)
            resume = chat.session_id
            earlier = [(m.role, m.text) for m in chat.messages[:-2] if m.text]
            text = chat.messages[-2].text
        prompt = text if resume or not earlier else context.chat_history(earlier, text, HISTORY_LIMIT)

        sandbox = TaskSandbox(self.env, self.layout, self._folder(turn.chat_id), root, [], preferences.extra_readonly_paths)
        shared = [self.layout.global_rules.resolve(), self.layout.global_library.resolve()]
        turn.readable = [Path(p).resolve() for p in preferences.extra_readonly_paths] + shared
        turn.rules = Rules(root.resolve(), sandbox.tmp.resolve(), allow_web=preferences.allow_web)
        system_file = sandbox.control / "system_prompt.md"
        system_file.write_text(system, "utf-8")
        marker = f"chat-{turn.chat_id}"
        environment = sandbox.prepare(
            info.path,
            {
                "AVS_TASK_ID": self.runner.marker(marker),
                "AVS_TASK_TOKEN": turn.token,
                "AVS_PROJECT_DIR": str(root),
                "AVS_AGENT_URL": f"http://127.0.0.1:{self.env.port}/api/agent/chat",
            },
        )
        tools = (*READ_TOOLS, *(WEB_TOOLS if preferences.allow_web else ()))
        command = self.runner.cli.command(
            info, settings=sandbox.settings(1, tools=tools, matcher="*"), system_prompt=system_file, schema=None, resume=resume,
            model=preferences.model, effort=preferences.effort, budget=preferences.max_budget_usd, tools=tools, readable=turn.readable, partial=True,
        )  # fmt: skip
        errors = sandbox.control.parent / "stderr.txt"
        with errors.open("wb") as stderr:
            process = subprocess.Popen(sandbox.wrap(command), cwd=root, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=stderr, start_new_session=True)  # fmt: skip
        turn.activity = "Thinking"
        self._publish(turn)
        try:
            final = self._follow(turn, process, prompt)
        finally:
            self._end(process, marker)
        if final:
            self._measure(turn, final, continued=bool(resume))
        said = redact(errors.read_text("utf-8", errors="replace")[-2000:]).strip()
        if final is None or final.get("is_error") or process.returncode != 0:
            said = redact(str((final or {}).get("result") or "")) or said or f"Claude Code ended with exit code {process.returncode}."
            if resume and "No conversation found" in said:
                raise SessionLost
            if str((final or {}).get("subtype", "")).startswith("error_max_budget"):
                raise Failure("budget_reached", "The spending limit was reached.", "Raise the limit in Settings, then try again.")
            code, hint, _, message = classify_failure(said, turn.api_error)
            if code == "not_signed_in":
                self.runner.cli.forget()
            raise Failure(code, f"{message} It said: {said[-500:]}", hint.replace("use Continue", "send your message again")
                          .replace("Use Continue", "Send your message again"))  # fmt: skip
        if not turn.text:
            turn.parts = [str(final.get("result") or "").strip()]
        if not turn.text:
            raise Failure("no_answer", "Claude gave no answer.", "Send your message again.")

    def _measure(self, turn: Turn, final: dict, *, continued: bool) -> None:
        """Claude Code reports the tokens of this answer, but the cost of the whole session up to now."""
        turn.usage, total = token_usage(final) or None, final.get("total_cost_usd")
        if total is None:
            return
        with self.db.write() as session:
            chat = session.get(Chat, turn.chat_id)
            before = chat.session_cost if continued else 0
            chat.session_cost = total
        if before is not None:  # unknown for a session from before the app kept it
            turn.cost = total - before if total >= before else total

    def _follow(self, turn: Turn, process: subprocess.Popen, prompt: str) -> dict | None:
        lines: queue.Queue[bytes | None] = queue.Queue()

        def read() -> None:
            for line in process.stdout:
                lines.put(line)
            lines.put(None)

        def feed() -> None:
            try:
                process.stdin.write(prompt.encode())
                process.stdin.close()
            except OSError:
                pass  # it ended early; the exit code tells the story

        threading.Thread(target=read, daemon=True).start()
        threading.Thread(target=feed, daemon=True).start()
        deadline, final = time.monotonic() + TIME_LIMIT, None
        while True:
            if turn.stop:
                raise Failure(turn.stop, "AI Video Studio was closed while Claude was answering.", "Send your message again.")
            if time.monotonic() > deadline:
                raise Failure("timeout", f"The answer took longer than {TIME_LIMIT // 60} minutes.", "Ask for less at once.")
            try:
                line = lines.get(timeout=0.3)
            except queue.Empty:
                continue
            if line is None:
                return final
            try:
                event = json.loads(line)
            except ValueError:
                continue
            final = self._event(turn, event) or final

    def _event(self, turn: Turn, event: dict) -> dict | None:
        kind = event.get("type")
        if kind == "result":
            return event
        if event.get("parent_tool_use_id"):
            return None
        if kind == "system" and event.get("subtype") == "init":
            with self.db.write() as session:
                session.get(Chat, turn.chat_id).session_id = event.get("session_id")
        elif kind == "system" and event.get("subtype") == "api_retry":
            turn.api_error, turn.activity = event.get("error"), "The Claude service does not answer. Trying again"
            self._publish(turn)
        elif kind == "rate_limit_event":
            self.runner.usage_limits = {"at": now().isoformat(), **(event.get("rate_limit_info") or {})}
        elif kind == "stream_event":
            delta = event.get("event", {}).get("delta", {})
            if delta.get("type") == "text_delta":
                turn.draft += delta.get("text", "")
                turn.activity = "Writing"
                self._publish(turn, soon=True)
        elif kind == "assistant":
            turn.api_error = event.get("error")
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "text":  # the complete text replaces the pieces
                    turn.draft = ""
                    if block["text"].strip() and not event.get("error"):
                        turn.parts.append(block["text"].strip())
                elif block.get("type") == "tool_use":
                    turn.activity = phase_of(block["name"], block.get("input", {}))[1]
            self._publish(turn)
        return None

    def _end(self, process: subprocess.Popen, marker: str) -> None:
        if process.poll() is None:
            for number in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(process.pid, number)
                    process.wait(timeout=KILL_AFTER)
                    break
                except ProcessLookupError:
                    break
                except subprocess.TimeoutExpired:
                    continue
        process.wait(timeout=KILL_AFTER)
        self.runner.kill_marked(marker)
