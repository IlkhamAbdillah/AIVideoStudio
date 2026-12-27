"""Checks that do not rely on Claude's own word."""

from __future__ import annotations

from pathlib import Path

from . import media
from .errors import StudioError
from .models import ProjectFormat, VideoOutput
from .paths import inside


def check_video(facts: dict | None, path: str, wanted: ProjectFormat) -> list[str]:
    """Problems of one final video. Empty means that it fits the format."""
    if not facts or not facts.get("width"):
        return ["FFmpeg cannot read it as a video."]
    problems = []
    if (facts["width"], facts["height"]) != (wanted.width, wanted.height):
        problems.append(f"The size is {facts['width']}x{facts['height']} instead of {wanted.width}x{wanted.height}.")
    if facts.get("fps") and abs(facts["fps"] - wanted.fps) > 0.05:
        problems.append(f"The frame rate is {facts['fps']:g} instead of {wanted.fps:g}.")
    if not facts.get("duration"):
        problems.append("It has no duration.")
    if problem := media.browser_problem(path, facts):
        problems.append(problem)
    return problems


def check_result(root: Path, result: dict | None, new_videos: list[VideoOutput], formats: dict[str, ProjectFormat], *, planning: bool = False) -> list[dict]:
    """[{name, ok, detail}] - a failed entry means the task did not succeed."""
    checks = []
    report = result or {}
    checks.append(
        {
            "name": "Result report",
            "ok": result is not None,
            "detail": "Claude reported its result." if result else "Claude ended without the required result report.",
        }
    )
    if planning:
        steps = report.get("plan") or []
        if result and report.get("outcome") == "planned":
            checks.append({"name": "Plan", "ok": bool(steps), "detail": f"{len(steps)} steps." if steps else "The plan has no steps."})
        return checks
    missing = []
    deliverables = report.get("deliverables", [])
    for item in deliverables:
        relative = item[len(str(root)) + 1 :] if item.startswith(f"{root}/") else item
        try:
            exists = inside(root, relative.removeprefix("./")).exists()
        except StudioError:
            exists = False
        if not exists:
            missing.append(item)
    if deliverables:
        checks.append(
            {
                "name": "Reported files",
                "ok": not missing,
                "detail": f"Missing: {', '.join(missing)}" if missing else f"All {len(deliverables)} reported files exist.",
            }
        )
    for video in new_videos:
        if video.kind != "final":
            continue
        problems = check_video(video.media, video.path, formats[video.format])
        checks.append({"name": video.path, "ok": not problems, "detail": " ".join(problems) or "Size, frame rate and encoding are right."})
    return checks
