"""Builds the sandbox policy for one task. The kernel part is app/agent_tools/sandbox_exec.py.

Two layers, both enforced by Linux Landlock and inherited by child processes:

* outer: the Claude process. It can read its own configuration (it needs the
  sign-in) and write to the permitted folders of one project.
* inner: every shell command Claude runs. The same, without Claude's configuration.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .config import AGENT_TOOLS, Env, Layout
from .errors import invalid
from .paths import FORMAT_DIRS, SHARED_DIRS, linux_path

LAUNCHER = AGENT_TOOLS / "sandbox_exec.py"
SYSTEM = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/lib32", "/etc", "/opt", "/proc", "/sys", "/var/lib", "/var/cache",
          "/run/systemd/resolve", "/run/resolvconf", "/mnt/wsl/resolv.conf"]  # fmt: skip
HOME_TOOLS = [".nvm", ".local/lib", ".local/bin", ".local/share/claude", ".local/share/fonts", ".fonts", ".cache/ms-playwright",
              ".cache/puppeteer", ".bun/bin", ".volta", ".pyenv"]  # fmt: skip
FORBIDDEN_HOME = [".ssh", ".aws", ".gnupg", ".claude", ".claude.json", ".config", ".docker", ".kube", ".netrc", ".git-credentials"]
KEEP_ENV = {"USER", "LOGNAME", "LANG", "LANGUAGE", "TZ", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy",
            "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "CLAUDE_CONFIG_DIR"}  # fmt: skip
KEEP_PREFIXES = ("LC_", "ANTHROPIC_", "CLAUDE_CODE_USE_", "CLAUDE_CODE_OAUTH_TOKEN")
CREDENTIAL_PREFIXES = ["ANTHROPIC_", "CLAUDE_CODE_OAUTH", "AWS_", "GOOGLE_", "GEMINI_", "OPENAI_", "AZURE_"]


def python() -> str:
    """The interpreter outside our virtual environment, which the sandbox can read."""
    return shutil.which("python3", path="/usr/bin:/bin") or os.path.realpath(sys.executable)


def landlock_abi() -> int:
    try:
        done = subprocess.run([python(), "-I", str(LAUNCHER), "--abi"], capture_output=True, text=True, timeout=10)
        return int(done.stdout.strip() or 0)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0


def check_readonly_path(raw: str, layout: Layout) -> Path:
    """An extra folder that tasks may read. Refuses anything that would defeat the sandbox.

    The user may open single projects, but not the folder of all of them or its trash."""
    path = Path(linux_path(raw))
    if not path.is_absolute() or not path.is_dir():
        raise invalid(f"{raw} is not an existing folder.", "Enter the full path of a folder.")
    real, home = path.resolve(), Path.home().resolve()
    projects = layout.projects.resolve()
    private = [home / n for n in FORBIDDEN_HOME] + [layout.database, layout.config, layout.task_data]
    if real != projects and real.is_relative_to(projects) and not real.relative_to(projects).parts[0].startswith("."):
        return real
    private.append(projects)
    if real == Path("/") or real == home or home.is_relative_to(real):
        raise invalid(f"{raw} is too broad.", "Choose the folder that holds the material, not one above it.")
    for item in private:
        if real.is_relative_to(item) or item.is_relative_to(real):
            raise invalid(f"{raw} contains private data and cannot be shared with tasks.")
    return real


def writable_dirs(project_dir: Path, target: str, scope: str) -> list[Path]:
    """What a task may change. A task limited to one format cannot touch shared files."""
    formats = FORMAT_DIRS.values() if target == "both" or scope == "project" else [FORMAT_DIRS[target]]
    shared = SHARED_DIRS if scope == "project" else ()
    return [project_dir / name for name in (*shared, *formats)]


class TaskSandbox:
    """Files for one attempt: control/ (read-only for Claude) and tmp/, which a continued attempt takes over from the one before."""

    def __init__(self, env: Env, layout: Layout, folder: Path, project_dir: Path, writable: list[Path], extra: list[str], *,
                 tmp: Path | None = None, command_minutes: int = 60) -> None:  # fmt: skip
        self.env, self.layout, self.project_dir, self.writable = env, layout, project_dir, writable
        self.control, self.tmp, self.command_minutes = folder / "control", tmp or folder / "tmp", command_minutes
        for path in (self.control, self.tmp, self.tmp / "home"):
            path.mkdir(parents=True, exist_ok=True)
        # A folder can disappear after it was opened, for example when its project is moved or deleted. That must not stop every task.
        self.extra = [check_readonly_path(p, layout) for p in extra if Path(p).is_dir()]
        self.enabled = landlock_abi() > 0
        if not self.enabled and env.require_sandbox:
            raise invalid(
                "This system cannot isolate Claude's file access (Landlock is not available).",
                "Use Linux 5.13 or newer. To run without this protection, set AVS_REQUIRE_SANDBOX=false.",
                "sandbox_unavailable",
            )

    def prepare(self, claude: str, marker: dict[str, str]) -> dict[str, str]:
        home = Path.home()
        config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
        state = home / ".claude.json"
        read = [
            *SYSTEM, *(str(home / t) for t in HOME_TOOLS), str(Path(claude).resolve().parent), str(Path(claude).parent),
            str(AGENT_TOOLS), str(self.project_dir), str(self.layout.global_rules), str(self.layout.global_library), *map(str, self.extra),
        ]  # fmt: skip
        if node := shutil.which("node"):
            read.append(str(Path(node).resolve().parents[1]))
        write = [*(str(p) for p in self.writable), str(self.tmp), "/dev"]
        uid = os.getuid()
        hidden = ["/run/docker.sock", "/var/run/docker.sock", "/run/podman", "/run/containerd", f"/run/user/{uid}", "/run/WSL",
                  "/run/dbus", "/run/snapd.socket", "/run/libvirt", "/mnt/wslg"]  # fmt: skip
        if not str(self.layout.root.resolve()).startswith("/tmp/") and not claude.startswith("/tmp/"):
            hidden.append("/tmp")  # tmux and other tools keep control sockets there; the task gets an empty one
            write.append("/tmp")
        else:
            hidden += [f"/tmp/tmux-{uid}", "/tmp/.X11-unix"]
        outer = {"rw": [*write, str(config), str(state)], "ro": [*read, str(self.control)], "hide": hidden}
        inner = {
            "rw": write,
            "ro": [*read, str(config / "shell-snapshots")],
            "unset_prefixes": CREDENTIAL_PREFIXES,
            "env": {
                "HOME": str(self.tmp / "home"),
                "PYTHONUSERBASE": str(home / ".local"),
                "npm_config_cache": str(self.tmp / "npm"),
                "PLAYWRIGHT_BROWSERS_PATH": str(home / ".cache/ms-playwright"),
            },
        }
        self._write("sandbox.json", outer)
        self._write("shell.json", inner)
        shell = self.control / "shell.sh"
        run = f'{python()} -I "{LAUNCHER}" "{self.control}/shell.json" -- ' if self.enabled else ""
        shell.write_text(f'#!/bin/bash\nexec {run}/bin/bash -c "$1"\n')
        shell.chmod(0o700)

        env = {k: v for k, v in os.environ.items() if k in KEEP_ENV or k.startswith(KEEP_PREFIXES)}
        # Folders the sandbox cannot read would only cause "permission denied" for the programs found there.
        # Windows folders in the WSL path are never readable, and looking at them is slow.
        reachable = [Path(p).resolve() for p in inner["ro"]]
        linux_path = [
            p
            for p in os.environ.get("PATH", "").split(":")
            if p.startswith("/") and not p.startswith("/mnt/") and any(Path(p).resolve().is_relative_to(r) for r in reachable)
        ]
        node_dir = [str(Path(node).parent)] if node else []
        path = list(dict.fromkeys([str(AGENT_TOOLS / "bin"), *node_dir, *linux_path, "/usr/bin", "/bin"]))
        return env | {
            "HOME": str(home),
            "PATH": ":".join(path),
            "TERM": "dumb",
            "SHELL": "/bin/bash",
            # A first-level Bash reads ~/.bashrc when its input is a socket, as it is here.
            "SHLVL": "2",
            "TMPDIR": str(self.tmp),
            "CLAUDE_CODE_TMPDIR": str(self.tmp),
            "CLAUDE_CODE_SHELL": "/bin/bash",
            "CLAUDE_CODE_SHELL_PREFIX": str(shell),
            "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR": "1",
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
            "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS": "1",
            "DISABLE_AUTOUPDATER": "1",
            "BASH_DEFAULT_TIMEOUT_MS": "600000",
            "BASH_MAX_TIMEOUT_MS": str(self.command_minutes * 60_000),
            **marker,
        }

    def settings(self, approval_minutes: int, *, tools: tuple[str, ...], matcher: str, server: str = "") -> Path:
        """`server`: the address of the only MCP server that may load."""
        hook = {
            "type": "command",
            "command": python(),
            "args": ["-I", str(AGENT_TOOLS / "authorize.py")],
            "timeout": approval_minutes * 60 + 120,
        }
        matchers = [matcher, "mcp__.*"] if server else [matcher]
        return self._write(
            "settings.json",
            {
                **({"allowedMcpServers": [{"serverUrl": f"{server}*"}]} if server else {}),
                "permissions": {"allow": list(tools), "disableBypassPermissionsMode": "disable"},
                "hooks": {"PreToolUse": [{"matcher": m, "hooks": [hook]} for m in matchers]},
                "includeCoAuthoredBy": False,
            },
        )

    def wrap(self, command: list[str]) -> list[str]:
        if not self.enabled:
            return command
        return [python(), "-I", str(LAUNCHER), str(self.control / "sandbox.json"), "--", *command]

    def _write(self, name: str, data: dict) -> Path:
        path = self.control / name
        path.write_text(json.dumps(data, indent=1), "utf-8")
        return path
