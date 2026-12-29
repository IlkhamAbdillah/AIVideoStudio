"""Everything that depends on the Claude Code command line, and nothing about projects or queues.

The flags used here were checked against `claude --help` of version 2.1.358 and
https://code.claude.com/docs/en/cli-reference. At run time the installed version
is inspected again: a missing required flag stops tasks with a clear message,
and a missing optional flag is simply not used.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

SPEAK = "text_to_speech"
REQUIRED = ("--print", "--output-format", "--verbose", "--restricted", "--tools", "--settings", "--permission-mode")
OPTIONAL = {
    "--strict-mcp-config": "ignores MCP servers of your own setup",
    "--permission-prompts": "never waits for a prompt nobody can see",
    "--json-schema": "structured result report",
    "--append-system-prompt-file": "rules at system level",
    "--system-prompt-snapshot": "uses the current rules when a session continues",
    "--resume": "continuing a stopped task",
    "--add-dir": "looking at pictures in the temporary folder and the global library",
    "--max-budget-usd": "spending limit",
    "--effort": "effort setting",
    "--model": "model setting",
    "--include-partial-messages": "chat answers that appear while they are written",
}
TOOLS = ("Bash", "Read", "Edit", "Write", "Glob", "Grep")
READ_TOOLS = ("Read", "Glob", "Grep")
WEB_TOOLS = ("WebSearch", "WebFetch")
INSTALL_HINT = "Install Claude Code from https://code.claude.com/docs/en/setup, then check again."
LOGIN_HINT = "Run `claude auth login` in a terminal on this computer, then check again."


@dataclass
class CliInfo:
    path: str | None = None
    version: str | None = None
    missing: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    signed_in: bool | None = None
    auth_method: str | None = None
    plan: str | None = None
    problem: str | None = None

    @property
    def ready(self) -> bool:
        return bool(self.path and not self.missing and self.signed_in and not self.problem)

    def supports(self, flag: str) -> bool:
        return flag not in self.unsupported


class ClaudeCli:
    def __init__(self, configured: str = "") -> None:
        self.configured = configured
        self._lock = threading.Lock()
        self._info: CliInfo | None = None
        self._checked = 0.0

    def find(self) -> str | None:
        if self.configured:
            return self.configured if os.access(self.configured, os.X_OK) else None
        return shutil.which("claude") or next(
            (str(p) for p in (Path.home() / ".local/bin/claude", Path("/usr/local/bin/claude")) if os.access(p, os.X_OK)),
            None,
        )

    def _run(self, path: str, *arguments: str, cwd: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [path, *arguments], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, cwd=cwd,
            env={**os.environ, "DISABLE_AUTOUPDATER": "1"},
        )  # fmt: skip

    def inspect(self, refresh: bool = False, max_age: float = 300) -> CliInfo:
        """Installation, supported flags and sign-in. Does not contact the model or use quota."""
        with self._lock:
            if self._info and not refresh and time.monotonic() - self._checked < max_age:
                return self._info
            info = CliInfo(path=self.find())
            if info.path is None:
                info.problem = "Claude Code was not found."
            else:
                try:
                    info.version = self._run(info.path, "--version").stdout.strip().split(" ")[0] or None
                    text = self._run(info.path, "--help").stdout
                    flags = set(re.findall(r"--[a-z][a-z-]+", text))
                    if "--append-system-prompt[-file]" in text:  # how --help abbreviates the pair
                        flags.add("--append-system-prompt-file")
                    info.missing = [f for f in REQUIRED if f not in flags]
                    info.unsupported = [f for f in OPTIONAL if f not in flags]
                    self._read_auth(info)
                except (OSError, subprocess.TimeoutExpired) as error:
                    info.problem = f"Claude Code did not answer: {error}"
            self._info, self._checked = info, time.monotonic()
            return info

    def _read_auth(self, info: CliInfo) -> None:
        done = self._run(info.path, "auth", "status")
        try:
            data = json.loads(done.stdout)
        except ValueError:
            info.problem = "Claude Code did not report its sign-in status."
            return
        # The reply also holds the account's e-mail address and organisation. Those are not kept.
        info.signed_in = bool(data.get("loggedIn"))
        info.auth_method = data.get("authMethod")
        info.plan = data.get("subscriptionType")

    def mcp_servers(self) -> str:
        """What `claude mcp list` prints. It contacts every server of the user, but not the model."""
        if not (path := self.find()):
            return ""
        # From the root folder, so that no project adds servers of its own.
        return self._run(path, "mcp", "list", cwd="/").stdout

    def forget(self) -> None:
        self._info = None

    def command(
        self, info: CliInfo, *, settings: Path, system_prompt: Path, schema: dict | None, resume: str | None,
        tools: tuple[str, ...], readable: list[Path], model: str = "", effort: str = "", budget: float = 0, partial: bool = False,
        connector: bool = False,
    ) -> list[str]:  # fmt: skip
        """The prompt itself goes to standard input. `readable`: folders outside the project that the file tools may open.
        `connector`: the settings let one MCP server of the user in, so they must not all be skipped."""
        if connector:  # finds the tools of the server without holding all their descriptions in the conversation
            tools = (*tools, "ToolSearch")
        command = [
            info.path, "--print", "--output-format", "stream-json", "--verbose",
            "--restricted", "--tools", ",".join(tools), "--settings", str(settings), "--permission-mode", "dontAsk",
        ]  # fmt: skip

        def add(flag: str, *values: str) -> None:
            if info.supports(flag):
                command.extend((flag, *values))

        if not connector:
            add("--strict-mcp-config")
        add("--permission-prompts", "none")
        add("--append-system-prompt-file", str(system_prompt))
        add("--system-prompt-snapshot", "off")
        if readable:  # only opens the tools; the hook and the kernel still decide what may be written
            add("--add-dir", *map(str, readable))
        if schema:
            add("--json-schema", json.dumps(schema, separators=(",", ":")))
        if partial:
            add("--include-partial-messages")
        if model:
            add("--model", model)
        if effort:
            add("--effort", effort)
        if budget:
            add("--max-budget-usd", f"{budget:g}")
        if resume:
            add("--resume", resume)
        return command


# ---- Reading the event stream -------------------------------------------------

_RENDER = re.compile(r"\b(remotion\s+(render|still)|manim\b|(?:studio\s+)?blender\b|melt\b|ffmpeg\s+(?!-version|-hide_banner\s+-(?:version|encoders|filters)))")
_CHECK = re.compile(r"\b(studio\s+(probe|check)|ffprobe)\b")
_MAKE = re.compile(r"\bstudio\s+(voice\s+(generate|save)|sound\s+copy)\b")


def phase_of(tool: str, data: dict) -> tuple[str, str]:
    """The execution phase that a tool call really stands for."""
    if tool == "Bash":
        command = str(data.get("command", ""))
        note = str(data.get("description") or command.split("\n")[0])[:160]
        if _CHECK.search(command) and not _RENDER.search(command):
            return "validating", note
        if _MAKE.search(command):
            return "producing", note
        if _RENDER.search(command):
            return "rendering", note
        return "waiting_tool", note
    if tool in ("Write", "Edit"):
        return "producing", f"{'Writing' if tool == 'Write' else 'Editing'} {short_path(data.get('file_path'))}"
    if tool in WEB_TOOLS:
        return "waiting_tool", f"Looking up {data.get('query') or data.get('url') or 'the web'}"[:160]
    if tool == "Read":
        return "running", f"Reading {short_path(data.get('file_path'))}"
    if tool.startswith("mcp__"):
        name = tool.split("__")[-1]
        return ("producing" if name == SPEAK and not data.get("dry_run") else "waiting_tool"), f"Fish Audio: {name.replace('_', ' ')}"
    return "running", f"Using {tool}"


def short_path(path) -> str:
    """The part of a path below the project folder, as far as it can be told."""
    parts = Path(str(path or "")).parts
    for index, part in enumerate(parts):
        if part == "projects" and len(parts) > index + 2:
            return "/".join(parts[index + 2 :])
    return "/".join(parts[-3:]) or "a file"


def token_usage(final: dict) -> dict[str, int]:
    """The token counts of the event that ends a run."""
    return {k: v for k, v in (final.get("usage") or {}).items() if k.endswith("_tokens") and isinstance(v, int)}


def result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", f"[{b.get('type')}]") for b in content if isinstance(b, dict))
    return ""


def classify_failure(text: str, api_error: str | None = None) -> tuple[str, str, bool, str]:
    """(code, hint, worth retrying automatically, short message) for a failed run."""
    low = text.lower()
    if api_error in ("authentication_failed", "oauth_org_not_allowed") or re.search(r"/login|not logged in|invalid api key|authentication", low):
        return "not_signed_in", LOGIN_HINT, False, "Claude Code is not signed in."
    if api_error in ("billing_error", "account_on_hold"):
        return "billing", "Check the plan or billing of the Anthropic account.", False, "Anthropic refused the request for a billing reason."
    if re.search(r"(usage|session|weekly|5-hour|hit your) limit|limit reached", low):
        return "usage_limit", "Wait until the limit resets, then use Continue.", False, "The Claude usage limit has been reached."
    if api_error == "model_not_found" or "model_not_found" in low:
        return "model_not_found", "Change the model in Settings.", False, "The chosen model is not available."
    if api_error in ("rate_limit", "overloaded", "server_error") or re.search(r"overloaded|\b(429|500|502|503|529)\b|connection error|timed out", low):
        return "service_unavailable", "This is usually temporary. Use Continue in a few minutes.", True, "The Claude service was temporarily unavailable."
    return "claude_error", "Open the execution log to see what happened.", False, "Claude Code ended with an error."
