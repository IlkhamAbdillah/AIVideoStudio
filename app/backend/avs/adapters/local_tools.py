"""Programs on this computer. Claude runs them itself, inside the sandbox; here they are only detected."""

from __future__ import annotations

import re
import shutil
import subprocess

from .base import Adapter, Health


def run(command: list[str], timeout: float = 20) -> str | None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (done.stdout or done.stderr) if done.returncode == 0 else None


class FFmpeg(Adapter):
    name, title, kind = "ffmpeg", "FFmpeg", "composition"
    about = "Composition, rendering, inspection and previews."

    def health(self) -> Health:
        text = run(["ffmpeg", "-hide_banner", "-version"])
        if not text or not shutil.which("ffprobe"):
            return Health("unavailable", "FFmpeg or ffprobe was not found.", "Install it, for example: sudo apt install ffmpeg")
        version = text.split()[2]
        encoders = run(["ffmpeg", "-hide_banner", "-encoders"]) or ""
        filters = run(["ffmpeg", "-hide_banner", "-filters"]) or ""
        facts = {
            "version": version,
            "encoders": [e for e in ("libx264", "libx265", "libsvtav1", "libvpx-vp9", "aac", "libmp3lame", "libopus") if f" {e} " in encoders],
            "filters": [f for f in ("drawtext", "subtitles", "loudnorm", "sidechaincompress", "zoompan", "xfade") if f" {f} " in filters],
        }  # fmt: skip
        if "libx264" not in facts["encoders"] or "aac" not in facts["encoders"]:
            return Health("limited", f"Version {version}, without H.264 or AAC encoding.", "Install a full FFmpeg build.", facts)
        return Health("ready", f"Version {version}.", "", facts)

    def guide(self, health: Health) -> str:
        if not health.usable:
            return ""
        return f"FFmpeg {health.facts['version']} with encoders {', '.join(health.facts['encoders'])}; filters {', '.join(health.facts['filters'])}."


class CommandTool(Adapter):
    """A program found on the PATH. `usage` is advice for Claude."""

    def __init__(self, name: str, title: str, kind: str, command: list[str], usage: str, fix: str, about: str = "") -> None:
        self.name, self.title, self.kind, self.command, self.usage, self.fix, self.about = name, title, kind, command, usage, fix, about

    def health(self) -> Health:
        if not shutil.which(self.command[0]):
            return Health("unavailable", "Not installed. It is optional.", self.fix)
        text = run(self.command, timeout=30)
        if text is None:
            return Health("unavailable", f"Installed, but `{' '.join(self.command)}` failed.", self.fix)
        version = re.search(r"\d+(\.\d+)+", text)
        return Health("ready", f"Version {version[0]}." if version else "Installed.", "", {"version": version[0] if version else None})

    def guide(self, health: Health) -> str:
        return self.usage if health.usable else ""


class Pillow(CommandTool):
    """Drawing with Python, detected in the interpreter that tasks use."""

    def __init__(self, python: str) -> None:
        super().__init__("pillow", "Pillow", "image", [python, "-c", "import PIL; print(PIL.__version__)"],
                         "Python 3 with Pillow (PIL) can draw frames, titles and diagrams.", "pip install --user pillow",
                         "Drawn pictures and text with Python.")  # fmt: skip


def optional_tools(python: str) -> list[Adapter]:
    return [
        CommandTool(
            "node", "Remotion (via Node.js)", "animation", ["node", "--version"],
            "Node.js is available, so Remotion (React video) can be used in work/remotion. Installing its packages asks the user first. "
            "Render with `npx remotion render`, once per format with its own composition.",
            "Install Node.js 20 or newer.", "React-based animation. Installed per project when first needed.",
        ),
        CommandTool("manim", "Manim", "animation", ["manim", "--version"], "Manim is available for mathematical animation.",
                    "pip install manim", "Mathematical animation."),
        CommandTool("imagemagick", "ImageMagick", "image", ["convert", "-version"], "ImageMagick is available for image processing.",
                    "sudo apt install imagemagick", "Image processing."),
        Pillow(python),
    ]  # fmt: skip
