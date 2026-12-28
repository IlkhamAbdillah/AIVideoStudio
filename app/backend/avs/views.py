"""Database rows to API responses."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import chains, media, plans
from .models import Approval, Asset, AssetVersion, Project, Revision, Task, TaskExecution, VideoOutput
from .paths import display_path
from .runner import FINISHED
from .studio import Studio


def task(studio: Studio, session: Session, t: Task, *, full: bool = False) -> dict:
    project = session.get(Project, t.project_id)
    chain = chains.of(session, t)
    first, t = chain[0], chain[-1]
    ids = [c.id for c in chain]
    revision = session.scalar(select(Revision).where(Revision.task_id == first.id))
    number = chains.revision_number(session, revision) if revision else None
    out = {
        "id": first.id, "project_id": t.project_id, "project_name": project.name, "type": t.type, "instruction": first.instruction,
        "target_format": t.target_format, "scope": t.scope, "scene_ref": t.scene_ref, "status": t.status,
        "status_detail": studio.runner.queue_reason(session, t) if t.status == "queued" else t.status_detail,
        "outcome": t.outcome, "summary": (t.result or {}).get("summary"), "error_code": t.error_code, "error_message": t.error_message,
        "error_hint": t.error_hint, "recoverable": t.recoverable, "attempts": sum(c.attempts for c in chain),
        "parent_task_id": chains.number(session, first.parent_task_id), "revision": number,
        "created_at": first.created_at, "started_at": t.started_at, "finished_at": t.finished_at,
        "active": t.status not in FINISHED, "can_resume": bool(t.session_id),
        "planning": t.planning, "plan_task_id": chains.number(session, t.plan_task_id), "plan_step": t.plan_step,
    }  # fmt: skip
    if full:
        root = studio.library.root(project)
        videos = session.scalars(select(VideoOutput).where(VideoOutput.task_id.in_(ids)).order_by(VideoOutput.id))
        approvals = session.scalars(select(Approval).where(Approval.task_id.in_(ids)).order_by(Approval.id))
        changes = [[{"path": o.path, "change": o.change, "size": o.size, "asset_id": o.asset_id} for o in c.outputs] for c in chain]
        executions, before = [], 0
        for c in chain:
            executions += [{**execution(e, root), "attempt": before + e.attempt} for e in c.executions]
            before += c.attempts
        out |= {
            "task_ids": ids, "result": t.result, "checks": t.checks, "rule_versions": t.rule_versions,
            "outputs": chains.merge_changes(changes), "videos": [video(studio, session, v) for v in videos], "executions": executions,
            "approvals": [approval(session, a) for a in approvals], "answers": chains.answers(chain),
            "follow_ups": list(session.scalars(select(Task.id).where(Task.parent_task_id == t.id).order_by(Task.id))),
            "revision_detail": {**revision_view(revision), "number": number} if revision else None,
            "plan": plans.view(session, plan) if (plan := t if t.planning else t.plan_task_id and session.get(Task, t.plan_task_id)) else None,
        }  # fmt: skip
    return out


def execution(e: TaskExecution, root: Path) -> dict:
    return {
        "id": e.id, "attempt": e.attempt, "mode": e.mode, "pid": e.pid, "session_id": e.session_id, "cli_version": e.cli_version, "model": e.model,
        "command": e.command, "log_file": str(root / e.log_path) if e.log_path else None, "status": e.status, "exit_code": e.exit_code,
        "stderr": e.stderr_tail, "usage": e.usage, "cost_usd": e.cost_usd, "turns": e.turns, "started_at": e.started_at, "ended_at": e.ended_at,
    }  # fmt: skip


def revisions(session: Session, project_id: int) -> list[dict]:
    """Newest first."""
    rows = session.scalars(select(Revision).where(Revision.project_id == project_id).order_by(Revision.number))
    by_task = {r.task_id: r for r in rows}
    firsts = session.scalars(select(Task).where(Task.id.in_(by_task), ~chains.IS_ANSWER))
    listed = []
    for number, first in enumerate(sorted(firsts, key=lambda t: by_task[t.id].number), 1):
        chain = chains.of(session, first)
        parts = [by_task[t.id] for t in chain if t.id in by_task]
        listed.append({
            **revision_view(parts[0]), "number": number, "status": chain[-1].status, "instruction": first.instruction,
            "answers": [{"message": a["message"], "at": a["at"]} for a in chains.answers(chain)],
            "summary": parts[-1].summary, "finished_at": parts[-1].finished_at,
            "new_videos": [v for r in parts for v in r.new_videos], "changed_files": chains.merge_changes([r.changed_files for r in parts]),
        })  # fmt: skip
    return listed[::-1]


def revision_view(r: Revision) -> dict:
    return {
        "id": r.id, "number": r.number, "task_id": r.task_id, "kind": r.kind, "target_format": r.target_format, "summary": r.summary,
        "affected_files": r.affected_files, "base_videos": r.base_videos, "new_videos": r.new_videos, "changed_files": r.changed_files,
        "created_at": r.created_at, "finished_at": r.finished_at,
    }  # fmt: skip


def approval(session: Session, a: Approval) -> dict:
    t = session.get(Task, a.task_id)
    project = session.get(Project, t.project_id)
    return {"id": a.id, "task_id": a.task_id, "project_id": t.project_id, "project_name": project.name, "tool": a.tool, "reason": a.reason,
            "detail": a.detail, "status": a.status, "created_at": a.created_at, "decided_at": a.decided_at}  # fmt: skip


def asset(a: Asset) -> dict:
    folder, _, name = a.path.rpartition("/")
    return {
        "id": a.id, "project_id": a.project_id, "path": a.path, "folder": folder, "name": name, "kind": a.kind, "mime": a.mime, "size": a.size,
        "media": a.media, "version": a.version, "task_id": a.task_id, "created_at": a.created_at, "updated_at": a.updated_at,
        "missing": a.missing_at is not None, "text": media.is_text(a.path),
        "thumbnail": a.missing_at is None and (a.kind in ("image", "video") or a.kind == "audio"),
    }  # fmt: skip


def asset_versions(session: Session, a: Asset, root: Path) -> list[dict]:
    rows = session.scalars(select(AssetVersion).where(AssetVersion.asset_id == a.id).order_by(AssetVersion.number.desc()))
    return [
        {"number": v.number, "size": v.size, "task_id": v.task_id, "created_at": v.created_at, "current": v.number == a.version and not a.missing_at,
         "available": (v.number == a.version and not a.missing_at) or bool(v.stored_path and (root / v.stored_path).is_file())}
        for v in rows
    ]  # fmt: skip


def latest_video(session: Session, project_id: int, kind: str, final: str = "final") -> VideoOutput | None:
    return session.scalar(
        select(VideoOutput).where(VideoOutput.project_id == project_id, VideoOutput.format == kind, VideoOutput.kind == final)
        .order_by(VideoOutput.version.desc())
    )  # fmt: skip


def video(studio: Studio, session: Session, v: VideoOutput) -> dict:
    project = session.get(Project, v.project_id)
    newest = session.scalar(
        select(func.max(VideoOutput.version)).where(VideoOutput.project_id == v.project_id, VideoOutput.format == v.format, VideoOutput.kind == v.kind)
    )
    file = studio.library.video_file(project, v)
    original = studio.library.root(project) / v.path
    return {
        "id": v.id, "project_id": v.project_id, "project_name": project.name, "asset_id": v.asset_id, "task_id": v.task_id, "format": v.format,
        "kind": v.kind, "version": v.version, "latest": v.version == newest, "path": v.path, "size": v.size, "media": v.media,
        "available": file is not None, "location": display_path(original if original.is_file() and file else file or original),
        "exported": display_path(Path(v.exported_path)) if v.exported_path else None,
        "playback_problem": media.browser_problem(v.path, v.media), "created_at": v.created_at,
    }  # fmt: skip


def project(studio: Studio, session: Session, p: Project, *, full: bool = False) -> dict:
    formats = []
    for kind in ("long", "short"):
        f = next((x for x in p.formats if x.kind == kind), None)
        if f is None:
            continue
        newest = latest_video(session, p.id, kind) or latest_video(session, p.id, kind, "render")
        formats.append(
            {
                "kind": kind, "enabled": f.enabled, "width": f.width, "height": f.height, "aspect": media.aspect_name(f.width, f.height), "fps": f.fps,
                "target_seconds": f.target_seconds, "status": f.status, "status_task_id": f.status_task_id,
                "latest_video": video(studio, session, newest) if newest else None,
            }
        )  # fmt: skip
    active = session.scalars(select(Task).where(Task.project_id == p.id, Task.status.not_in(FINISHED)).order_by(Task.id)).all()
    running = [t for t in active if t.status != "queued"]
    last = session.scalar(select(Task).where(Task.project_id == p.id).order_by(Task.id.desc()))
    counts = dict(session.execute(select(Asset.kind, func.count()).where(Asset.project_id == p.id, Asset.missing_at.is_(None)).group_by(Asset.kind)).all())
    changed = session.scalar(select(func.max(Asset.updated_at)).where(Asset.project_id == p.id))
    times = [t for t in (p.updated_at, changed, last and (last.finished_at or last.started_at or last.created_at)) if t]
    out = {
        "id": p.id, "name": p.name, "description": p.description, "instructions": p.instructions, "archived": p.archived_at is not None,
        "created_at": p.created_at, "last_activity": max(times), "formats": formats, "status": overall([f for f in formats if f["enabled"]], active),
        "active_tasks": [task(studio, session, t) for t in (running or active)[:4]], "queued": len(active) - len(running),
        "last_task": task(studio, session, last) if last else None, "file_counts": counts, "folder": display_path(studio.library.root(p)),
        "output": display_path(studio.output_dir() / p.dir_name), "stored": bool(p.location),
    }  # fmt: skip
    if full:
        recent = session.scalars(
            select(Asset).where(Asset.project_id == p.id, Asset.missing_at.is_(None), Asset.path.contains("/"), ~Asset.path.startswith("references/"))
            .order_by(Asset.updated_at.desc()).limit(12)
        )  # fmt: skip
        out["recent_files"] = [asset(a) for a in recent]
        latest = session.scalar(select(Task).where(Task.project_id == p.id, Task.planning.is_(True)).order_by(Task.id.desc()).limit(1))
        plan = plans.view(session, latest) if latest and latest.status in ("planned", "completed") else None
        out["plan"] = plan if plan and plan["next"] else None  # only while steps are left
    return out


def overall(formats: list[dict], active: list[Task]) -> str:
    """The most urgent state of the formats in use."""
    if any(t.status == "waiting_approval" for t in active):
        return "waiting_approval"
    if any(t.status != "queued" for t in active):
        return "in_production"
    if active:
        return "queued"
    states = [f["status"] for f in formats]
    for state in ("needs_input", "planned", "failed", "in_progress"):
        if state in states:
            return state
    if states and all(s == "ready" for s in states):
        return "ready"
    return "in_progress" if "ready" in states else "not_started"


def scenes(root: Path) -> dict:
    """scripts/scenes.json, if Claude has written one. Problems are shown instead of hidden."""
    path = root / "scripts" / "scenes.json"
    if not path.is_file() or path.is_symlink():
        return {"path": None, "scenes": [], "problem": None}
    try:
        data = json.loads(path.read_text("utf-8"))
        items = data["scenes"] if isinstance(data, dict) else data
        if not isinstance(items, list) or not all(isinstance(s, dict) for s in items):
            raise ValueError("it is not a list of scenes")
        return {"path": "scripts/scenes.json", "scenes": items[:500], "problem": None}
    except (OSError, ValueError, KeyError) as error:
        return {"path": "scripts/scenes.json", "scenes": [], "problem": f"scenes.json cannot be read: {error}"}
