"""Routes for the `studio` command and the permission hook of a running task.

The token identifies one running task, is valid only while it runs, and reaches
nothing but that task's own project.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from . import media, policy, validation
from .activity import record
from .adapters.base import ImageProvider, VoiceProvider
from .adapters.blender import Blender
from .errors import StudioError, conflict, invalid
from .models import Approval, Project, ProjectFormat, VideoOutput, now
from .paths import FORMAT_DIRS, existing_file, inside, scan, slugify
from .runner import Running
from .schemas import BlenderIn, FileRef, ImageIn, NextVersion, SoundCopy, SoundQuery, ToolCall, VoiceIn
from .studio import Studio

MAX_DETAIL = 20_000
router = APIRouter(prefix="/api/agent", tags=["running task"], include_in_schema=False)


def current(request: Request) -> Running:
    header = request.headers.get("authorization", "")
    run = request.app.state.studio.runner.by_token(header.removeprefix("Bearer ").strip())
    if run is None or run.policy is None:
        raise StudioError("unauthorized", "This is only available to a running task.", status=401)
    return run


Run = Annotated[Running, Depends(current)]


@router.post("/authorize")
def authorize(call: ToolCall, run: Run, request: Request) -> dict:
    studio = request.app.state.studio
    if call.tool == "Bash":
        detail = str(call.input.get("command", ""))
        decision = policy.judge_command(detail, run.policy)
    elif call.tool in ("Read", "Edit", "Write"):
        detail = str(call.input.get("file_path", ""))
        decision = policy.judge_file(call.tool, detail, run.policy, run.extra_read, [w.resolve() for w in run.writable])
    elif call.tool == "WebFetch":
        detail = str(call.input.get("url", ""))
        decision = policy.judge_url(detail)
    else:
        decision = policy.Decision("deny", f"The tool {call.tool} is not available to tasks.")
    if decision.action == "allow":
        return {"decision": "allow"}
    if decision.action == "deny":
        with studio.db.write() as session:
            record(session, "security", f"Refused {call.tool} for task {run.task_id}: {detail[:300]}", level="warning",
                   project_id=run.project_id, task_id=run.task_id, reason=decision.reason)  # fmt: skip
        return {"decision": "deny", "reason": decision.reason}
    return {"decision": "pending", "approval_id": ask(studio, run, call.tool, decision.reason, detail)}


@router.post("/chat/authorize")
def authorize_chat(call: ToolCall, request: Request) -> dict:
    """The hook of a chat. Its token opens no other route, and nothing here can be approved by the user."""
    chats = request.app.state.studio.chats
    turn = chats.by_token(request.headers.get("authorization", "").removeprefix("Bearer ").strip())
    if turn is None or turn.rules is None:
        raise StudioError("unauthorized", "This is only available to a running chat.", status=401)
    decision = chats.judge(turn, call.tool, call.input)
    return {"decision": decision.action, "reason": decision.reason}


def ask(studio: Studio, run: Running, tool: str, reason: str, detail: str) -> int:
    with studio.db.write() as session:
        approval = Approval(task_id=run.task_id, tool=tool, reason=reason, detail=detail[:MAX_DETAIL])
        session.add(approval)
        session.flush()
        record(session, "security", f"Task {run.task_id} asks for permission: {detail[:300]}", level="warning",
               project_id=run.project_id, task_id=run.task_id, reason=reason)  # fmt: skip
    studio.runner.approval_started(run, approval.id, reason)
    return approval.id


def answer(studio: Studio, run: Running, approval_id: int) -> str:
    """pending | approved | denied | expired"""
    with studio.db.write() as session:
        approval = session.get(Approval, approval_id)
        if approval is None or approval.task_id != run.task_id:
            raise StudioError("not_found", "Unknown request.", status=404)
        waited = (now() - approval.created_at).total_seconds() / 60
        if approval.status == "pending" and waited > studio.preferences().approval_timeout_minutes:
            approval.status, approval.decided_at = "expired", now()
        status = approval.status
    if status != "pending" and run.pending_approval == approval_id:
        studio.runner.approval_ended(run, status)
    return status


def refusal(status: str) -> str:
    return "The user did not allow this. Do not try another way to do the same." if status == "denied" else "Nobody answered in time."


@router.get("/approvals/{approval_id}")
def approval_state(approval_id: int, run: Run, request: Request) -> dict:
    status = answer(request.app.state.studio, run, approval_id)
    if status == "pending":
        return {"decision": "pending", "approval_id": approval_id}
    return {"decision": "allow"} if status == "approved" else {"decision": "deny", "reason": refusal(status)}


@router.get("/capabilities")
def capabilities(run: Run, request: Request) -> dict:
    registry = request.app.state.studio.registry
    return {
        name: {"title": registry.adapters[name].title, "kind": registry.adapters[name].kind, "status": h.status, "detail": h.detail, "facts": h.facts}
        for name, h in registry.all_health(max_age=10).items()
    }  # fmt: skip


@router.post("/next-version")
def next_version(body: NextVersion, run: Run, request: Request) -> dict:
    studio = request.app.state.studio
    kind, folder = ("render", "renders") if body.draft else ("final", "final_video")
    with studio.db.read() as session:
        project = session.get(Project, run.project_id)
        top = session.scalar(
            select(func.max(VideoOutput.version)).where(
                VideoOutput.project_id == run.project_id, VideoOutput.format == body.format, VideoOutput.kind == kind
            )
        ) or 0  # fmt: skip
        name = slugify(project.name)
    _writable(run, f"{FORMAT_DIRS[body.format]}/{folder}/x")
    number = top + 1
    while (path := run.project_dir / FORMAT_DIRS[body.format] / folder / f"{name}_{body.format}_v{number:03d}.mp4").exists():
        number += 1
    return {"path": str(path.relative_to(run.project_dir)), "version": number}


@router.post("/probe")
def probe(body: FileRef, run: Run) -> dict:
    facts = media.probe(existing_file(run.project_dir, body.path))
    if facts is None:
        raise invalid("FFmpeg cannot read this file.")
    return facts


@router.post("/check")
def check(body: FileRef, run: Run, request: Request) -> dict:
    facts = media.probe(existing_file(run.project_dir, body.path))
    with request.app.state.studio.db.read() as session:
        wanted = session.scalar(select(ProjectFormat).where(ProjectFormat.project_id == run.project_id, ProjectFormat.kind == body.format))
    if wanted is None:
        raise invalid("The project does not use this format.")
    problems = validation.check_video(facts, body.path, wanted)
    return {"ok": not problems, "problems": problems, "facts": facts}


def _writable(run: Running, relative: str) -> Path:
    target = inside(run.project_dir, relative)
    if not any(target.is_relative_to(w.resolve()) for w in run.writable):
        raise StudioError("not_writable", "This task may not write there.", status=403)
    return target


def produce(run: Running, relative: str, suffixes: set[str], make: Callable[[Path], dict | None]) -> dict:
    """Let a provider write to a private file first, then publish it under its final name without replacing anything."""
    target = _writable(run, relative)
    if target.suffix.lower() not in suffixes:
        raise invalid(f"The file name must end in {' or '.join(sorted(suffixes))}.")
    if target.exists():
        raise conflict(f"{relative} already exists.", "Use a new version name.", "output_exists")
    # tmp/ is inside the task's own area, but the name is not predictable for it.
    temporary = run.sandbox.control / f"provider-{threading.get_ident()}-{os.urandom(6).hex()}{target.suffix}"
    try:
        facts = make(temporary) or {}
        info = media.probe(temporary)
        if info is None:
            raise StudioError("invalid_output", "The provider returned a file that cannot be read.", status=502)
        target.parent.mkdir(parents=True, exist_ok=True)
        target = _writable(run, relative)  # folders may have changed while the provider worked
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        except FileExistsError:
            raise conflict(f"{relative} already exists.", "Use a new version name.", "output_exists") from None
        with os.fdopen(fd, "wb") as out, temporary.open("rb") as source:
            while chunk := source.read(1 << 20):
                out.write(chunk)
    finally:
        temporary.unlink(missing_ok=True)
    return {"path": relative, **info, **facts}


@router.get("/voice/list")
def voice_list(run: Run, request: Request) -> dict:
    return {"voices": request.app.state.studio.registry.first(VoiceProvider).voices()}


@router.post("/voice/generate")
def voice_generate(body: VoiceIn, run: Run, request: Request) -> dict:
    studio = request.app.state.studio
    with studio.db.read() as session:
        project = session.get(Project, run.project_id)
        key, name = f"avs-{project.dir_name}"[:64], project.name
    scene = re.sub(r"[^A-Za-z0-9_-]+", "_", f"t{run.task_id}_{Path(body.out).stem}")[:56] + "_" + os.urandom(3).hex()
    provider = studio.registry.first(VoiceProvider)
    return produce(run, body.out, {".wav", ".mp3"} if provider.name != "voice_studio" else {".wav"}, lambda target: provider.generate(
        project_key=key, project_name=name, scene=scene, text=body.text, voice=body.voice, language=body.language, style=body.style,
        pace=body.pace, target=target,
    ))  # fmt: skip


@router.post("/sound/list")
def sound_list(body: SoundQuery, run: Run, request: Request) -> dict:
    return {"sounds": request.app.state.studio.registry.first(VoiceProvider).sounds(body.kind, body.search)}


@router.post("/sound/copy")
def sound_copy(body: SoundCopy, run: Run, request: Request) -> dict:
    provider = request.app.state.studio.registry.first(VoiceProvider)
    suffix = Path(body.name).suffix.lower()
    return produce(run, body.out, {suffix}, lambda target: provider.copy_sound(body.kind, body.name, target))


@router.post("/image/generate")
def image_generate(body: ImageIn, run: Run, request: Request) -> dict:
    provider = request.app.state.studio.registry.first(ImageProvider)
    return produce(run, body.out, {".png", ".jpg", ".webp"}, lambda target: provider.generate(request=body.request, target=target))


@router.post("/blender")
def blender(body: BlenderIn, run: Run, request: Request) -> dict:
    """Runs a script in a Blender outside the sandbox, after the user has approved exactly this script."""
    studio: Studio = request.app.state.studio
    tool: Blender = studio.registry.adapters["blender"]
    health = studio.registry.health("blender")
    if not health.usable or not health.facts["hosted"]:
        raise StudioError("blender_missing", health.detail if not health.usable else "Run `blender` directly.", status=503)
    out = _writable(run, body.out)
    if out.is_file():
        raise invalid("--out must be a folder.")
    blend = existing_file(run.project_dir, body.blend) if body.blend else None
    content = existing_file(run.project_dir, body.script).read_bytes()
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise invalid("The script must be UTF-8 text.") from None
    heading = f"studio blender --script {body.script} --out {body.out}" + (f" --blend {body.blend}" if body.blend else "")
    heading += (f" -- {' '.join(body.values)}" if body.values else "") + "\n\n"
    if len(heading) + len(text) > MAX_DETAIL:
        raise invalid("The script is too long for the user to review.", f"Keep it below {MAX_DETAIL - 1000} characters, and put data in a JSON file.")
    digest = hashlib.sha256(content).hexdigest()
    if studio.preferences().confirm_blender and digest not in run.approved_scripts:
        number = ask(studio, run, "Blender", "This script runs in Blender outside the project isolation, with access to all your files.", heading + text)
        while (status := answer(studio, run, number)) == "pending":
            if not studio.runner.is_live(run):
                raise conflict("The task has ended.")
            time.sleep(0.5)
        if status != "approved":
            raise StudioError("not_allowed", refusal(status), status=403)
        run.approved_scripts.add(digest)
    # Blender gets a copy the task cannot change, so what runs is what was approved.
    script = run.sandbox.control / f"blender-{digest[:16]}.py"
    script.write_bytes(content)
    out.mkdir(parents=True, exist_ok=True)
    out = _writable(run, body.out)
    before = scan(out)
    log = run.sandbox.control / f"blender-{os.urandom(6).hex()}.log"
    printed = tool.execute(script=script, project=run.project_dir, out=out, blend=blend, values=body.values, log=log,
                           stopped=lambda: not studio.runner.is_live(run))  # fmt: skip
    files = sorted(name for name, facts in scan(out).items() if before.get(name) != facts)
    if not files:
        raise StudioError("no_output", "Blender ended without writing a file to the output folder.", status=502, details=printed[-4000:])
    return {"out": body.out, "file_count": len(files), "files": files[:200], "log_end": printed[-1500:]}
