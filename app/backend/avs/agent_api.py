"""Routes for the `studio` command and the permission hook of a running task.

The token identifies one running task, is valid only while it runs, and reaches
nothing but that task's own project.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from . import media, policy, validation
from .activity import record
from .adapters import connector
from .adapters.base import SoundProvider, VoiceProvider
from .adapters.blender import Blender
from .adapters.fish_audio import FishAudio
from .errors import StudioError, conflict, invalid
from .models import Approval, Project, ProjectFormat, VideoOutput, now
from .paths import FORMAT_DIRS, existing_file, inside, scan, slugify
from .runner import Running, Wait, cpus_for
from .schemas import BlenderIn, FileRef, NextVersion, SoundCopy, SoundQuery, ToolCall, VoiceIn, VoiceSave, VoiceService
from .studio import Studio

MAX_DETAIL = 20_000
MAX_SOUNDS = 100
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
    if run.planning and call.tool == "Bash":
        detail, decision = str(call.input.get("command", "")), policy.Decision("deny", "This task only plans. Commands run when the user starts a step.")
    elif call.tool == "Bash":
        detail = str(call.input.get("command", ""))
        decision = policy.judge_command(detail, run.policy)
    elif call.tool in ("Read", "Edit", "Write"):
        detail = str(call.input.get("file_path", ""))
        decision = policy.judge_file(call.tool, detail, run.policy, run.extra_read, [w.resolve() for w in run.writable])
    elif call.tool == "WebFetch":
        detail = str(call.input.get("url", ""))
        decision = policy.judge_url(detail)
    elif run.connector and call.tool.startswith(run.connector):
        detail = json.dumps(call.input, ensure_ascii=False)
        reason = connector.refusal(call.tool.removeprefix(run.connector), call.input, run.planning)
        decision = policy.Decision("deny" if reason else "allow", reason)
    else:
        detail, decision = "", policy.Decision("deny", f"The tool {call.tool} is not available to tasks.")
    if decision.action == "allow":
        return {"decision": "allow"}
    if decision.action == "deny":
        with studio.db.write() as session:
            record(session, "security", f"Refused {call.tool} for task {run.task_id}: {detail[:300]}", level="warning",
                   project_id=run.project_id, task_id=run.task_id, reason=decision.reason)  # fmt: skip
        return {"decision": "deny", "reason": decision.reason}
    # The result of the tool, which Claude Code reports with the same id, tells when the command has ended.
    key = studio.runner.command_key(run, call.id) if call.id else ""
    return approval_state(ask(studio, run, call.tool, detail, Wait(key, "command", decision.reason)), run, request)


@router.post("/chat/authorize")
def authorize_chat(call: ToolCall, request: Request) -> dict:
    """The hook of a chat. Its token opens no other route, and nothing here can be approved by the user."""
    chats = request.app.state.studio.chats
    turn = chats.by_token(request.headers.get("authorization", "").removeprefix("Bearer ").strip())
    if turn is None or turn.rules is None:
        raise StudioError("unauthorized", "This is only available to a running chat.", status=401)
    decision = chats.judge(turn, call.tool, call.input)
    return {"decision": decision.action, "reason": decision.reason}


def ask(studio: Studio, run: Running, tool: str, detail: str, wait: Wait) -> int:
    with studio.db.write() as session:
        approval = Approval(task_id=run.task_id, tool=tool, reason=wait.reason, detail=detail[:MAX_DETAIL])
        session.add(approval)
        session.flush()
        record(session, "security", f"Task {run.task_id} asks for permission: {detail[:300]}", level="warning",
               project_id=run.project_id, task_id=run.task_id, reason=wait.reason)  # fmt: skip
    studio.runner.approval_started(run, approval.id, wait)
    return approval.id


def answer(studio: Studio, run: Running, approval_id: int) -> str:
    """pending | approved | auto | denied | expired. With automatic approval, asking takes the turn as soon as it is free."""
    auto, turns, wait = studio.preferences().auto_approve, studio.runner.turns, run.waits.get(approval_id)
    with studio.db.write() as session:
        approval = session.get(Approval, approval_id)
        if approval is None or approval.task_id != run.task_id:
            raise StudioError("not_found", "Unknown request.", status=404)
        if approval.status == "pending" and wait:
            if auto and wait.kind == "blender":
                wait.since = now()  # only a command has a limit here: the hook that waits for it is ended by Claude Code
            if auto and turns.take(wait.key or f"approval:{approval_id}", wait.kind, run.task_id):
                approval.status, approval.decided_at = "auto", now()
                record(session, "security", f"Approved automatically for task {run.task_id}: {approval.detail[:300]}",
                       project_id=run.project_id, task_id=run.task_id, reason=approval.reason)  # fmt: skip
            elif (now() - wait.since).total_seconds() / 60 > studio.preferences().approval_timeout_minutes:
                approval.status, approval.decided_at = "expired", now()
        status = approval.status
    if status == "pending":
        studio.runner.show_status(run)  # automatic approval may have been switched meanwhile
        return status
    if wait and status == "approved" and wait.key:
        turns.hold(wait.key, wait.kind, run.task_id)
    elif wait and (status in ("denied", "expired") or not wait.key):
        turns.release(wait.key or f"approval:{approval_id}")  # without an id nobody would notice the end
    studio.runner.approval_ended(run, approval_id, status)
    return status


def refusal(studio: Studio, status: str) -> str:
    if status == "denied":
        return "The user did not allow this. Do not try another way to do the same."
    return "Other programs took too long to finish. Try it again." if studio.preferences().auto_approve else "Nobody answered in time."


@router.get("/approvals/{approval_id}")
def approval_state(approval_id: int, run: Run, request: Request) -> dict:
    studio = request.app.state.studio
    status = answer(studio, run, approval_id)
    if status == "pending":
        return {"decision": "pending", "approval_id": approval_id}
    return {"decision": "allow"} if status in ("approved", "auto") else {"decision": "deny", "reason": refusal(studio, status)}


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
def voice_list(run: Run, request: Request, provider: VoiceService | None = None, search: str = "", language: str = "") -> dict:
    found = request.app.state.studio.registry.first(VoiceProvider, provider)
    return {"provider": found.name, "voices": found.voices(search[:200], language[:35])}


@router.post("/voice/generate")
def voice_generate(body: VoiceIn, run: Run, request: Request) -> dict:
    studio = request.app.state.studio
    with studio.db.read() as session:
        project = session.get(Project, run.project_id)
        key, name = f"avs-{project.dir_name}"[:64], project.name
    scene = re.sub(r"[^A-Za-z0-9_-]+", "_", f"t{run.task_id}_{Path(body.out).stem}")[:56] + "_" + os.urandom(3).hex()
    provider = studio.registry.first(VoiceProvider, body.provider)
    return produce(run, body.out, {".wav", ".mp3"} if provider.name != "voice_studio" else {".wav"}, lambda target: provider.generate(
        project_key=key, project_name=name, scene=scene, text=body.text, voice=body.voice, language=body.language, style=body.style,
        pace=body.pace, target=target,
    ))  # fmt: skip


@router.post("/voice/save")
def voice_save(body: VoiceSave, run: Run, request: Request) -> dict:
    """Stores speech that Claude made with the Fish Audio connection."""
    fish: FishAudio = request.app.state.studio.registry.adapters["fish_audio"]
    return produce(run, body.out, {".wav", ".mp3"}, lambda target: fish.download(body.url, target))


@router.post("/sound/list")
def sound_list(body: SoundQuery, run: Run, request: Request) -> dict:
    found = request.app.state.studio.registry.first(SoundProvider).sounds(body.kind, body.search)
    out = {"total": len(found), "sounds": found[:MAX_SOUNDS]}
    return out | ({"note": f"Only the first {MAX_SOUNDS} are listed. Narrow it down with --search."} if len(found) > MAX_SOUNDS else {})


@router.post("/sound/copy")
def sound_copy(body: SoundCopy, run: Run, request: Request) -> dict:
    provider = request.app.state.studio.registry.first(SoundProvider)
    suffix = Path(body.name).suffix.lower()
    return produce(run, body.out, {suffix}, lambda target: provider.copy_sound(body.kind, body.name, target))


def _gone(request: Request) -> bool:
    """Whether the command that asked has ended, for example at its own time limit. Then nobody needs the answer."""
    try:
        return anyio.from_thread.run(request.is_disconnected)
    except RuntimeError:  # the server is closing
        return True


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
    ended = lambda: not studio.runner.is_live(run) or _gone(request)  # noqa: E731
    key = f"blender:{os.urandom(8).hex()}"
    try:
        _wait_for_blender(studio, run, digest, heading + text, key, ended)
        return _run_blender(studio, run, tool, body, digest, content, blend, ended)
    finally:
        studio.runner.turns.release(key)


def _wait_for_blender(studio: Studio, run: Running, digest: str, shown: str, key: str, ended: Callable[[], bool]) -> None:
    """Returns when this script is approved and, with automatic approval, when it is its turn."""
    wait = Wait(key, "blender", "This script runs in Blender outside the project isolation, with access to all your files.")
    if studio.preferences().confirm_blender and digest not in run.approved_scripts:
        number = ask(studio, run, "Blender", shown, wait)
        while (status := answer(studio, run, number)) == "pending":
            if ended():
                _withdraw(studio, run, number)
                raise conflict("The task or its command has ended.")
            time.sleep(0.5)
        if status not in ("approved", "auto"):
            raise StudioError("not_allowed", refusal(studio, status), status=403)
        run.approved_scripts.add(digest)
        return
    try:
        while studio.preferences().auto_approve and not studio.runner.turns.take(key, "blender", run.task_id):
            run.waits[key] = wait
            studio.runner.show_status(run)
            if ended():
                raise conflict("The task or its command has ended.")
            time.sleep(0.5)
        studio.runner.turns.hold(key, "blender", run.task_id)
    finally:
        if run.waits.pop(key, None):
            studio.runner.show_status(run)


def _withdraw(studio: Studio, run: Running, number: int) -> None:
    """The question disappears together with the command that asked it."""
    with studio.db.write() as session:
        approval = session.get(Approval, number)
        if approval.status == "pending":
            approval.status, approval.decided_at = "expired", now()
    studio.runner.approval_ended(run, number, "expired")


def _run_blender(studio: Studio, run: Running, tool: Blender, body: BlenderIn, digest: str, content: bytes, blend: Path | None,
                 ended: Callable[[], bool]) -> dict:  # fmt: skip
    # Blender gets a copy the task cannot change, so what runs is what was approved.
    script = run.sandbox.control / f"blender-{digest[:16]}.py"
    script.write_bytes(content)
    out = _writable(run, body.out)
    out.mkdir(parents=True, exist_ok=True)
    out = _writable(run, body.out)
    before = scan(out)
    log = run.sandbox.control / f"blender-{os.urandom(6).hex()}.log"
    with studio.heavy.program(run, f"Blender runs {Path(body.script).name}"):
        printed = tool.execute(script=script, project=run.project_dir, out=out, blend=blend, values=body.values, log=log, stopped=ended,
                               threads=len(cpus_for(studio.preferences().cpu_percent)))  # fmt: skip
    files = sorted(name for name, facts in scan(out).items() if before.get(name) != facts)
    if not files:
        raise StudioError("no_output", "Blender ended without writing a file to the output folder.", status=502, details=printed[-4000:])
    return {"out": body.out, "file_count": len(files), "files": files[:200], "log_end": printed[-1500:]}
