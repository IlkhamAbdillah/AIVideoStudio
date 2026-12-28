"""Blender. A Linux Blender on the PATH runs inside the sandbox like any other program.

A Windows Blender (or one named in AVS_BLENDER_BIN) cannot: Windows programs started from WSL are outside every Linux
restriction, and a Blender script is a full Python program. So the app starts it for the task, after the user has seen the script.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from ..errors import StudioError
from ..paths import on_wsl, windows_path
from .base import Adapter, Health
from .local_tools import run

INSTALLS = ("Program Files/Blender Foundation/*/blender.exe", "Program Files (x86)/Steam/steamapps/common/Blender/blender.exe")
LIMIT_SECONDS = 24 * 3600  # a safety net: a run ends with the command that asked for it, which has its own limit
PID_LINE = re.compile(r"^AVS_PID (\d+)", re.M)


def _version_key(path: Path) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", path.parent.name)]


class Blender(Adapter):
    name, title, kind = "blender", "Blender", "animation"
    about = "3D animation."

    def __init__(self, configured: str = "") -> None:
        self.configured = configured
        self._versions: dict[tuple[str, int], str] = {}

    def find(self) -> tuple[Path | None, bool]:
        """(program, started by the app instead of inside the sandbox)"""
        if self.configured:
            path = Path(self.configured)
            return (path if path.is_file() else None), True
        if found := shutil.which("blender", path=":".join(p for p in os.environ.get("PATH", "").split(":") if not p.startswith("/mnt/"))):
            return Path(found), False
        if on_wsl():
            for pattern in INSTALLS:
                if installs := sorted(Path("/mnt/c").glob(pattern), key=_version_key):
                    return installs[-1], True
        return None, False

    def health(self) -> Health:
        path, hosted = self.find()
        if path is None:
            if self.configured:
                return Health("unavailable", f"{self.configured} does not exist.", "Correct AVS_BLENDER_BIN in .env and restart.")
            return Health("unavailable", "Not installed. It is optional.", "Install Blender, or set AVS_BLENDER_BIN in .env.")
        key = (str(path), path.stat().st_mtime_ns)
        if key not in self._versions:
            found = re.search(r"Blender (\d+(\.\d+)+)", run([str(path), "--version"], timeout=60) or "")
            if not found:
                return Health("unavailable", f"{path} did not start.", "Start Blender once by hand and look for an error.")
            self._versions[key] = found[1]
        windows = path.suffix.lower() == ".exe"
        where = "Windows installation. The app starts it for tasks." if windows else "Started by the app." if hosted else ""
        return Health("ready", f"Version {self._versions[key]}. {where}".strip(), "", {"version": self._versions[key], "hosted": hosted, "windows": windows})

    def guide(self, health: Health) -> str:
        if not health.usable:
            return ""
        if not health.facts["hosted"]:
            return f"Blender {health.facts['version']} is available: `blender -b file.blend -a`."
        note = "Blender runs on Windows, so these are Windows paths: " if health.facts["windows"] else ""
        return f"""Blender {health.facts["version"]} is available, only through this command (there is no `blender` program in your shell):
  studio blender --script work/blender/scene_004.py --out work/blender/scene_004 [--blend FILE.blend] [-- VALUE ...]
The script runs with Blender's Python (bpy) in the background. Read `args = sys.argv[sys.argv.index("--") + 1:]`: args[0] is the
project folder, args[1] the output folder, then your values. {note}Build every path with
os.path.join from args[0] and args[1], and write only into args[1]. The user approves each new script text once, so keep one self-contained
script and pass what changes (frame range, scene) as values; a changed script asks again. Blender starts with factory settings: set
the engine, resolution and frame rate in the script. Use EEVEE: it renders on the graphics card. Use Cycles only when the look needs it,
and then choose the graphics card as its device in the script; on the processor it is slow. Render image
sequences and encode them with FFmpeg. Let the script skip pictures that exist (or set `render.use_overwrite = False`), so that a render
that was interrupted goes on where it stopped.
Start one Blender run at a time, never several side by side: they share one computer and may have to wait for each other. Waiting counts
towards the limit of your Bash call, so give that call the longest timeout.
Look at one test frame before rendering a whole scene."""

    def execute(
        self, *, script: Path, project: Path, out: Path, blend: Path | None, values: list[str], log: Path, stopped: Callable[[], bool], threads: int
    ) -> str:
        """Runs until Blender ends, the limit is reached or `stopped()`. Returns what it printed."""
        program, _ = self.find()
        if program is None:
            raise StudioError("blender_missing", "Blender is not available any more.", status=503)
        windows = program.suffix.lower() == ".exe"
        shown = windows_path if windows else str
        command = [
            str(program), "--background", "--factory-startup", "--disable-autoexec", "--offline-mode", "--python-exit-code", "1", "--threads", str(threads),
            *([shown(blend)] if blend else []), "--python-expr", "import os; print('AVS_PID', os.getpid(), flush=True)",
            "--python", shown(script), "--", shown(project), shown(out), *values,
        ]  # fmt: skip
        env = {k: v for k, v in os.environ.items() if k != "WSLENV" and not k.startswith(("ANTHROPIC_", "CLAUDE_", "AVS_"))}
        with log.open("wb") as handle:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT, cwd=program.parent, env=env)
        end, problem = time.monotonic() + LIMIT_SECONDS, None
        try:
            while process.poll() is None:
                if stopped():
                    problem = StudioError("stopped", "The task or its command has ended.", status=409)
                elif time.monotonic() > end:
                    problem = StudioError(
                        "blender_timeout", f"Blender was stopped after {LIMIT_SECONDS // 3600} hours.", status=504, hint="Render fewer frames per run."
                    )
                if problem:
                    break
                time.sleep(0.25)
        finally:
            if process.poll() is None:
                self._kill(process, log, windows)
        text = log.read_text("utf-8", errors="replace")
        if problem:
            raise problem
        if process.returncode != 0:
            raise StudioError("blender_failed", f"Blender ended with exit code {process.returncode}.", status=502, details=text[-4000:])
        return text

    @staticmethod
    def _kill(process: subprocess.Popen, log: Path, windows: bool) -> None:
        if windows:
            # Ending the Linux side leaves the Windows program running, so it is ended by its own process number.
            for _ in range(40):
                found = PID_LINE.search(log.read_text("utf-8", errors="replace"))
                if found or process.poll() is not None:
                    break
                time.sleep(0.25)
            if found and process.poll() is None:
                run(["/mnt/c/Windows/System32/taskkill.exe", "/F", "/T", "/PID", found[1]])
        process.kill()
        process.wait(timeout=20)
