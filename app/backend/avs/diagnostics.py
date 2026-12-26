"""Checks for the diagnostics page. Each has a plain result and, if needed, what to do."""

from __future__ import annotations

import os
import tempfile
import time

from . import __version__
from .claude_cli import INSTALL_HINT, LOGIN_HINT, OPTIONAL
from .errors import StudioError
from .exporter import check_output_dir
from .paths import display_path
from .sandbox import landlock_abi
from .storage import disks
from .studio import Studio

STARTED = time.time()


def check(identifier: str, label: str, status: str, detail: str, fix: str = "") -> dict:
    return {"id": identifier, "label": label, "status": status, "detail": detail, "fix": fix}


def claude_checks(studio: Studio, refresh: bool) -> list[dict]:
    info = studio.cli.inspect(refresh=refresh)
    if not info.path:
        missing = check("claude", "Claude Code", "fail", info.problem or "Not found.", INSTALL_HINT)
        return [missing]
    out = [check("claude", "Claude Code", "ok", f"Version {info.version} at {info.path}")]
    if info.missing:
        out.append(check("claude_flags", "Claude Code compatibility", "fail", f"Missing options: {', '.join(info.missing)}", "Run `claude update`."))
    elif info.unsupported:
        lost = "; ".join(f"{f} ({OPTIONAL[f]})" for f in info.unsupported)
        out.append(check("claude_flags", "Claude Code compatibility", "warn", f"Works without: {lost}", "Run `claude update`."))
    else:
        out.append(check("claude_flags", "Claude Code compatibility", "ok", "Every option the app uses is supported."))
    if info.signed_in:
        plan = f", {info.plan} plan" if info.plan else ""
        out.append(check("claude_auth", "Claude Code sign-in", "ok", f"Signed in ({info.auth_method}{plan})."))
    else:
        out.append(check("claude_auth", "Claude Code sign-in", "fail", info.problem or "Not signed in.", LOGIN_HINT))
    return out


def run(studio: Studio, refresh: bool = False) -> dict:
    checks = claude_checks(studio, refresh)
    abi = landlock_abi()
    if abi:
        checks.append(check("sandbox", "Task isolation", "ok", f"File access of tasks is limited by the kernel (Landlock {abi})."))
    else:
        required = studio.env.require_sandbox
        checks.append(check("sandbox", "Task isolation", "fail" if required else "warn",
                            "Landlock is not available." + ("" if required else " Tasks run without kernel protection."),
                            "Use Linux 5.13 or newer with Landlock enabled."))  # fmt: skip
    layout = studio.layout
    try:
        with tempfile.NamedTemporaryFile(dir=layout.projects, prefix=".check-"):
            pass
        checks.append(check("storage", "Project storage", "ok", f"{layout.projects} can be written."))
    except OSError as error:
        checks.append(check("storage", "Project storage", "fail", f"{layout.projects}: {error.strerror}", "Correct the folder permissions."))
    try:
        output = check_output_dir(str(studio.output_dir()), layout)
        problem = studio.exporter.problem
        checks.append(
            check("output", "Output folder", "warn" if problem else "ok", problem or f"{display_path(output)['windows_path'] or output} can be written.")
        )
    except StudioError as error:
        checks.append(check("output", "Output folder", "warn", f"{error.message} Finished videos stay in the project folders until it works.",
                            "Choose another output folder below."))  # fmt: skip
    disk = disks(layout.projects)
    free, where = disk["free"] / 1024**3, f" on {disk['drive']}" if disk["drive"] else ""
    grows = " The Linux disk is a file there and grows with its content." if disk["wsl_disk"] else ""
    checks.append(check("disk", "Disk space", "ok" if free > 20 else "warn" if free > 3 else "fail", f"{free:.0f} GB free{where}.{grows}",
                        "" if free > 20 else "Clean up or move projects under Storage."))  # fmt: skip
    for name, label in (("ffmpeg", "FFmpeg"), ("voice_studio", "AI Voice Studio")):
        health = studio.registry.health(name, max_age=0 if refresh else 30)
        level = {"ready": "ok", "limited": "warn"}.get(health.status, "fail" if name == "ffmpeg" else "warn")
        checks.append(check(name, label, level, health.detail, health.fix))
    try:
        result = studio.db.check()
        last = studio.db.last_backup()
        checks.append(check("database", "Database", "ok" if result == "ok" else "fail",
                            f"Healthy, schema {studio.db.revision()}. Last backup: {last:%Y-%m-%d %H:%M} UTC." if last and result == "ok" else result,
                            "" if result == "ok" else f"Restore a file from {layout.backups}."))  # fmt: skip
    except Exception as error:
        checks.append(check("database", "Database", "fail", f"{type(error).__name__}", f"Restore a file from {layout.backups}."))
    state = studio.watcher.state
    checks.append(check("watcher", "File monitoring", "ok" if state in ("watching", "polling") else "warn",
                        {"watching": "Changes are noticed immediately.", "polling": "Folders are checked regularly."}.get(state, state),
                        "" if state in ("watching", "polling") else "The regular scan still finds changes. Set AVS_FORCE_POLLING=true."))  # fmt: skip
    checks.append(check("backend", "Backend", "ok", f"Version {__version__}, running for {int((time.time() - STARTED) / 60)} minutes, process {os.getpid()}."))
    built = (studio.env.frontend_dir / "index.html").is_file()
    checks.append(check("frontend", "Dashboard files", "ok" if built else "warn", "Built and served by the backend." if built else "Not built.",
                        "" if built else "Run python3 start.py."))  # fmt: skip
    order = {"fail": 0, "warn": 1, "ok": 2}
    return {"status": min((c["status"] for c in checks), key=order.__getitem__), "checks": checks, "usage_limits": studio.runner.usage_limits,
            "live_listeners": studio.bus.listeners}  # fmt: skip
