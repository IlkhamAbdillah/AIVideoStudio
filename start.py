#!/usr/bin/env python3
"""Install what is missing, build the dashboard if needed, and start AI Video Studio.

    python3 start.py              install if needed, then run until Ctrl+C
    python3 start.py --setup-only install and build, but do not start

Needs Linux or WSL, Python 3.12+, Node.js 20.9+ and FFmpeg. Standard library only.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / "bin" / "python"
BACKEND = ROOT / "app" / "backend"
FRONTEND = ROOT / "app" / "frontend"


def digest(paths: list[Path]) -> str:
    total = hashlib.sha256()
    for path in sorted(paths):
        total.update(str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes())
    return total.hexdigest()


def outdated(stamp: Path, value: str) -> bool:
    return not stamp.is_file() or stamp.read_text("ascii") != value


def install_python() -> None:
    if not PYTHON.exists():
        print("Creating the Python environment…", flush=True)
        venv.create(VENV, with_pip=True)
    stamp, value = VENV / ".avs-stamp", digest([BACKEND / "pyproject.toml"])
    if outdated(stamp, value):
        print("Installing Python packages…", flush=True)
        subprocess.run([PYTHON, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-e", str(BACKEND)], check=True)
        stamp.write_text(value, "ascii")


def build_dashboard() -> None:
    sources = [FRONTEND / f for f in ("package-lock.json", "next.config.ts", "tsconfig.json")]
    for folder in ("app", "components", "lib"):
        sources += [p for p in (FRONTEND / folder).rglob("*") if p.is_file()]
    stamp, value = FRONTEND / "out" / ".avs-stamp", digest(sources)
    if not outdated(stamp, value):
        return
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("Node.js was not found. Install Node.js 20.9 or newer to build the dashboard, then run this again.")
    print("Building the dashboard (first run or after an update)…", flush=True)
    subprocess.run([npm, "ci", "--no-audit", "--no-fund", "--loglevel=error"], cwd=FRONTEND, check=True)
    subprocess.run([npm, "run", "build", "--silent"], cwd=FRONTEND, check=True, env={**os.environ, "NEXT_TELEMETRY_DISABLED": "1"})
    stamp.write_text(value, "ascii")


def main() -> int:
    if sys.platform != "linux":
        print("AI Video Studio runs on Linux. On Windows, run it inside WSL.", file=sys.stderr)
        return 1
    if sys.version_info < (3, 12):
        print("AI Video Studio needs Python 3.12 or newer.", file=sys.stderr)
        return 1
    try:
        install_python()
        build_dashboard()
    except subprocess.CalledProcessError as error:
        print(f"\nSetup failed (exit code {error.returncode}). See Troubleshooting in docs/GUIDE.md.", file=sys.stderr)
        return 1
    for program, reason in (("ffmpeg", "Videos cannot be made or checked without it."), ("claude", "Tasks cannot run without Claude Code.")):
        if shutil.which(program) is None:
            print(f"Note: {program} was not found. {reason}", file=sys.stderr)
    if "--setup-only" in sys.argv[1:]:
        print("Ready. Start with: python3 start.py")
        return 0
    os.chdir(ROOT)
    os.execv(PYTHON, [str(PYTHON), "-m", "avs"])  # the server receives signals directly


if __name__ == "__main__":
    raise SystemExit(main())
