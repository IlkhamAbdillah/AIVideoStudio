"""The REST API used by the dashboard. Interactive documentation: /api/docs."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from sqlalchemy import func, or_, select

from . import __version__, chains, diagnostics, global_library, media, rules, views
from .activity import record
from .errors import StudioError, invalid, not_found
from .models import ActivityLog, Approval, Asset, Project, Task, VideoOutput
from .paths import display_path, existing_file, inside, open_in_file_manager, pick_folder, scan
from .runner import FINISHED
from .schemas import (
    DEFAULT_FORMATS,
    ChatIn,
    CleanupIn,
    DecisionIn,
    FolderIn,
    IntegrationIn,
    KeyIn,
    LibraryMoveIn,
    LoginIn,
    MoveIn,
    NewChatIn,
    PlanStartIn,
    PreferencesIn,
    ProjectIn,
    ProjectPatch,
    ReplyIn,
    RetryIn,
    RuleAddIn,
    RuleChangesIn,
    RuleIn,
    TaskIn,
)  # fmt: skip
from .security import COOKIE
from .storage import disks
from .studio import Studio

router = APIRouter(prefix="/api")


def get_studio(request: Request) -> Studio:
    return request.app.state.studio


S = Annotated[Studio, Depends(get_studio)]
Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]
TEXT_LIMIT = 1024 * 1024


# ---- access ----


@router.get("/auth/session", tags=["access"])
def session_state(request: Request) -> dict:
    guard = request.app.state.guard
    return {"signed_in": guard.signed_in(request), "login_required": guard.env.require_login}


@router.post("/auth/login", tags=["access"])
def login(body: LoginIn, request: Request, response: Response) -> dict:
    guard = request.app.state.guard
    if not guard.key_matches(body.key):
        raise StudioError("wrong_key", "That access key is not correct.", status=401,
                          hint="It is in the file config/access_key, and in the terminal where the app was started.")  # fmt: skip
    response.set_cookie(COOKIE, guard.session, max_age=30 * 86400, httponly=True, samesite="strict", path="/")
    return {"signed_in": True}


@router.post("/auth/logout", tags=["access"])
def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE, path="/")
    return {"signed_in": False}


# ---- monitoring ----


@router.get("/health", tags=["monitoring"])
def health() -> dict:
    return {"status": "ok", "app": "ai-video-studio", "version": __version__}


@router.get("/diagnostics", tags=["monitoring"])
def run_diagnostics(studio: S, refresh: bool = False) -> dict:
    return diagnostics.run(studio, refresh)


@router.get("/setup", tags=["monitoring"])
def setup(studio: S, refresh: bool = False) -> dict:
    """Whether tasks can run at all. The dashboard shows this on every page when something is missing."""
    checks = diagnostics.claude_checks(studio, refresh)
    return {"ready": all(c["status"] != "fail" for c in checks), "checks": checks}


@router.get("/events", tags=["monitoring"], response_class=StreamingResponse)
async def events(studio: S, request: Request) -> StreamingResponse:
    """Server-Sent Events. Each message names what changed; the page then loads it again."""

    async def stream():
        queue = studio.bus.subscribe()
        try:
            yield 'retry: 2000\ndata: {"type": "hello"}\n\n'
            while not studio.bus.closed:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"data: {json.dumps(event)}\n\n"
                except TimeoutError:
                    if await request.is_disconnected():
                        return
                    yield ": still here\n\n"
        finally:
            studio.bus.unsubscribe(queue)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/load", tags=["monitoring"])
def load(studio: S) -> dict:
    """Processor, graphics and memory use of this computer in the last minutes. Asking keeps the measurement running."""
    return studio.load.view()


@router.get("/heavy", tags=["monitoring"])
def heavy(studio: S) -> dict:
    """Tasks that use the processor or the graphics card heavily right now, and since when."""
    with studio.db.read() as session:
        return {
            "total_cores": os.cpu_count(),
            "items": [
                {"task_id": i.run.task_id, "project_name": session.get(Project, i.run.project_id).name, "kind": i.kind, "program": i.program,
                 "since": i.since, "cores": None if i.cores is None else round(i.cores, 1)}
                for i in studio.heavy.view()
            ],
        }  # fmt: skip


@router.get("/overview", tags=["monitoring"])
def overview(studio: S) -> dict:
    with studio.db.read() as session:
        active = session.scalars(select(Task).where(Task.status.not_in(FINISHED)).order_by(Task.id)).all()
        attention = session.scalars(
            select(Task).join(Project).where(
                Task.status.in_(("needs_input", "planned", "failed")), Project.deleted_at.is_(None), Project.archived_at.is_(None)
            ).order_by(Task.id.desc()).limit(200)
        ).all()  # fmt: skip
        # Only the newest task of a project matters here; later instructions replaced the older ones.
        # An answered task runs again, so the last start counts, not the number.
        started = func.coalesce(Task.started_at, Task.created_at)
        newest = dict(session.execute(select(Task.project_id, Task.id).order_by(started, Task.id)).all())
        attention = [t for t in attention if newest[t.project_id] == t.id]
        projects = session.scalars(
            select(Project).where(Project.deleted_at.is_(None), Project.archived_at.is_(None)).order_by(Project.updated_at.desc()).limit(8)
        ).all()
        pending = session.scalars(select(Approval).where(Approval.status == "pending").order_by(Approval.id)).all()
        return {
            "active": [views.task(studio, session, t) for t in active],
            "attention": [views.task(studio, session, t) for t in attention[:6]],
            "approvals": [views.approval(session, a) for a in pending],
            "projects": [views.project(studio, session, p) for p in projects],
            "usage_limits": studio.runner.usage_limits,
        }


@router.get("/activity", tags=["monitoring"])
def activity(
    studio: S, project_id: int | None = None, task_id: int | None = None, category: str | None = None, level: str | None = None,
    q: str = "", limit: Limit = 100, offset: Offset = 0,
) -> dict:  # fmt: skip
    with studio.db.read() as session:
        where = []
        for column, value in ((ActivityLog.project_id, project_id), (ActivityLog.task_id, task_id), (ActivityLog.category, category),
                              (ActivityLog.level, level)):  # fmt: skip
            if value:
                where.append(column == value)
        if q:
            where.append(ActivityLog.message.icontains(q, autoescape=True))
        total = session.scalar(select(func.count()).select_from(ActivityLog).where(*where))
        rows = session.execute(
            select(ActivityLog, Project.name).outerjoin(Project).where(*where).order_by(ActivityLog.id.desc()).limit(limit).offset(offset)
        ).all()
        return {
            "total": total,
            "items": [
                {"id": a.id, "at": a.at, "level": a.level, "category": a.category, "message": a.message, "project_id": a.project_id,
                 "project_name": name, "task_id": a.task_id, "data": a.data}
                for a, name in rows
            ],
        }  # fmt: skip


# ---- projects ----


@router.get("/projects", tags=["projects"])
def list_projects(studio: S, archived: bool = False) -> dict:
    with studio.db.read() as session:
        state = Project.archived_at.is_not(None) if archived else Project.archived_at.is_(None)
        rows = session.scalars(select(Project).where(Project.deleted_at.is_(None), state).order_by(Project.updated_at.desc())).all()
        return {"projects": [views.project(studio, session, p) for p in rows]}


@router.get("/projects/defaults", tags=["projects"])
def project_defaults() -> dict:
    return {"formats": [f.model_dump() for f in DEFAULT_FORMATS.values()]}


@router.post("/projects", tags=["projects"], status_code=201)
def create_project(body: ProjectIn, studio: S) -> dict:
    return get_project(studio.create_project(body), studio)


@router.get("/projects/{project_id}", tags=["projects"])
def get_project(project_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        return views.project(studio, session, studio.project(session, project_id), full=True)


@router.patch("/projects/{project_id}", tags=["projects"])
def patch_project(project_id: int, body: ProjectPatch, studio: S) -> dict:
    studio.update_project(project_id, body)
    return get_project(project_id, studio)


@router.delete("/projects/{project_id}", tags=["projects"])
def delete_project(project_id: int, studio: S, confirm: str = "") -> dict:
    """`confirm` must be the exact project name. The folder is moved to projects/.trash."""
    return {"deleted": True, "moved_to": str(studio.delete_project(project_id, confirm))}


@router.post("/projects/{project_id}/open-folder", tags=["projects"])
def open_folder(project_id: int, studio: S, path: str = "") -> dict:
    """Show a folder or file of this project in the file manager of this computer."""
    with studio.db.read() as session:
        target = inside(studio.library.root(studio.project(session, project_id)), path)
    if not target.exists():
        raise not_found("The folder")
    open_in_file_manager(target)
    return {"opened": str(target)}


@router.get("/projects/{project_id}/scripts", tags=["projects"])
def scripts(project_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        root = studio.library.root(studio.project(session, project_id))
        found = session.scalars(
            select(Asset).where(
                Asset.project_id == project_id, Asset.missing_at.is_(None),
                or_(Asset.path.startswith("scripts/"), Asset.path.like("long\\_form/scenes/%", escape="\\"), Asset.path.startswith("shorts/scenes/")),
            ).order_by(Asset.path)
        )  # fmt: skip
        return {"files": [views.asset(a) for a in found], **views.scenes(root)}


@router.get("/projects/{project_id}/revisions", tags=["projects"])
def revisions(project_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        studio.project(session, project_id)
        return {"revisions": views.revisions(session, project_id)}


@router.put("/projects/{project_id}/files", tags=["projects"], status_code=201)
async def upload(project_id: int, request: Request, studio: S, folder: str, name: str) -> dict:
    """Add one file to references/ or assets/. The body is the file itself. Nothing is replaced."""
    with studio.db.read() as session:
        project = studio.project(session, project_id)
        studio.storage.require_workspace(project)
        root = studio.library.root(project)
    temporary, target = studio.save_upload(root, folder, name)
    size = await _receive(request, temporary, target)
    relative = str(target.relative_to(root.resolve()))

    def register() -> int | None:
        with studio.db.write() as session:
            record(session, "file", f"Added by you: {relative}", project_id=project_id)
        studio.library.sync_project(project_id, final=True)

        with studio.db.read() as session:
            return session.scalar(select(Asset.id).where(Asset.project_id == project_id, Asset.path == relative))

    return {"path": relative, "size": size, "asset_id": await asyncio.to_thread(register)}


async def _receive(request: Request, temporary: Path, target: Path) -> int:
    """Stores the body of a request under a new name. Returns its size."""
    size = 0
    try:
        with temporary.open("xb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > 2 * 1024**3:
                    raise StudioError("too_large", "Files can be at most 2 GB.", status=413)
                await asyncio.to_thread(handle.write, chunk)
        if not size:
            raise invalid("The file is empty.")
        os.link(temporary, target)  # fails instead of replacing a file that appeared meanwhile
    finally:
        temporary.unlink(missing_ok=True)
    return size


# ---- tasks ----


@router.get("/tasks", tags=["tasks"])
def list_tasks(
    studio: S, project_id: int | None = None, state: Literal["active", "finished", "failed", "all"] = "all", limit: Limit = 50, offset: Offset = 0
) -> dict:
    with studio.db.read() as session:
        where = [~chains.IS_ANSWERED, *([Task.project_id == project_id] if project_id else [])]
        if state == "active":
            where.append(Task.status.not_in(FINISHED))
        elif state == "finished":
            where.append(Task.status.in_(FINISHED))
        elif state == "failed":
            where.append(Task.status.in_(("failed", "needs_input", "planned")))
        total = session.scalar(select(func.count()).select_from(Task).where(*where))
        order = Task.id.asc() if state == "active" else Task.id.desc()
        rows = session.scalars(select(Task).where(*where).order_by(order).limit(limit).offset(offset)).all()
        return {"total": total, "tasks": [views.task(studio, session, t) for t in rows]}


@router.post("/projects/{project_id}/tasks", tags=["tasks"], status_code=201)
def create_task(project_id: int, body: TaskIn, studio: S, response: Response) -> dict:
    task_id, created = studio.create_task(project_id, body)
    if not created:
        response.status_code = 200
    return get_task(task_id, studio)


@router.get("/tasks/{task_id}", tags=["tasks"])
def get_task(task_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        return views.task(studio, session, studio.task(session, task_id), full=True)


@router.post("/tasks/{task_id}/cancel", tags=["tasks"])
def cancel_task(task_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        newest = studio.task(session, task_id).id
    studio.runner.cancel(newest)
    return get_task(task_id, studio)


@router.post("/tasks/{task_id}/retry", tags=["tasks"])
def retry_task(task_id: int, studio: S, body: RetryIn | None = None) -> dict:
    """`resume` continues the Claude session, `fresh` starts over. Earlier attempts stay in the history."""
    studio.retry_task(task_id, (body or RetryIn()).mode)
    return get_task(task_id, studio)


@router.post("/tasks/{task_id}/reply", tags=["tasks"], status_code=201)
def reply(task_id: int, body: ReplyIn, studio: S) -> dict:
    """Answer a task that needs a decision, which then goes on. After any other end, a new task continues the conversation."""
    return get_task(studio.reply(task_id, body.message, body.request_key, body.shared_files), studio)


@router.post("/tasks/{task_id}/approve-rules", tags=["tasks"], status_code=201)
def approve_rules(task_id: int, body: RuleChangesIn, studio: S) -> dict:
    """Save rule changes that the task proposed, and let the task go on."""
    return get_task(studio.approve_rules(task_id, body.conflicts, body.message, body.request_key), studio)


@router.post("/tasks/{task_id}/plan/start", tags=["tasks"], status_code=201)
def start_plan(task_id: int, body: PlanStartIn, studio: S) -> dict:
    """Carry out the plan of this task up to a step. The steps run one after the other; a problem stops them."""
    return get_task(studio.start_plan(task_id, body.until), studio)


@router.post("/tasks/{task_id}/plan/stop", tags=["tasks"])
def stop_plan(task_id: int, studio: S) -> dict:
    """Let the running step finish, but start no further ones."""
    studio.stop_plan(task_id)
    return get_task(task_id, studio)


@router.post("/tasks/{task_id}/plan/close", tags=["tasks"])
def close_plan(task_id: int, studio: S) -> dict:
    """Put a plan away although steps are left. A running step still finishes; nothing is deleted."""
    studio.close_plan(task_id)
    return get_task(task_id, studio)


@router.post("/tasks/{task_id}/plan/reopen", tags=["tasks"])
def reopen_plan(task_id: int, studio: S) -> dict:
    """Show a closed plan again. No step starts."""
    studio.reopen_plan(task_id)
    return get_task(task_id, studio)


@router.get("/tasks/{task_id}/log", tags=["tasks"])
def task_log(task_id: int, studio: S, attempt: int | None = None, after: int = -1, limit: Annotated[int, Query(ge=1, le=5000)] = 1000) -> dict:
    """Entries with a number above `after`. Without an attempt, the newest one."""
    with studio.db.read() as session:
        chain = chains.of(session, studio.task(session, task_id))
        attempt = attempt or max(sum(t.attempts for t in chain), 1)
        task, own = chains.locate_attempt(chain, attempt)
        attempts = range(1, sum(t.attempts for t in chain) + 1)
        root = studio.library.root(session.get(Project, task.project_id))
    path = root / "logs" / f"task-{task.id:06d}-attempt-{own}.jsonl"
    entries = []
    if path.is_file():
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                except ValueError:  # the last line may still be incomplete
                    continue
                if entry["n"] > after:
                    entries.append(entry)
    return {"attempt": attempt, "attempts": sorted({*attempts, *([attempt] if entries else [])}), "entries": entries[:limit], "more": len(entries) > limit}


@router.get("/approvals", tags=["tasks"])
def approvals(studio: S) -> dict:
    with studio.db.read() as session:
        rows = session.scalars(select(Approval).where(Approval.status == "pending").order_by(Approval.id)).all()
        return {"auto": studio.preferences().auto_approve, "approvals": [views.approval(session, a) for a in rows]}


@router.post("/approvals/{approval_id}", tags=["tasks"])
def decide(approval_id: int, body: DecisionIn, studio: S) -> dict:
    studio.decide(approval_id, body.decision == "approve")
    return {"decided": body.decision}


# ---- rules ----


@router.get("/rules/global", tags=["rules"])
def global_rules(studio: S) -> dict:
    with studio.db.read() as session:
        return {"folder": display_path(studio.layout.global_rules), "rules": rules.view(session, studio.layout, None)}


@router.put("/rules/global", tags=["rules"])
def save_global_rule(body: RuleIn, studio: S) -> dict:
    with studio.db.write() as session:
        rules.save(session, studio.layout, None, body.name, body.content, body.base_version, body.note)
    studio.bus.publish("rules", project_id=None)
    return global_rules(studio)


@router.post("/rules/global/add", tags=["rules"])
def add_global_rule(body: RuleAddIn, studio: S) -> dict:
    """Adds text at the end of a global rule file, for example a rule suggested in the global chat."""
    with studio.db.write() as session:
        rules.add(session, studio.layout, None, body.name, body.text, body.note)
    studio.bus.publish("rules", project_id=None)
    return global_rules(studio)


@router.get("/rules/global/{name}/versions/{number}", tags=["rules"], response_class=PlainTextResponse)
def global_rule_version(name: str, number: int, studio: S) -> str:
    with studio.db.read() as session:
        return rules.version_text(session, None, name, number)


@router.get("/projects/{project_id}/rules", tags=["rules"])
def project_rules(project_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        project = studio.project(session, project_id)
        return {"global": rules.view(session, studio.layout, None), "project": rules.view(session, studio.layout, project)}


@router.put("/projects/{project_id}/rules", tags=["rules"])
def save_project_rule(project_id: int, body: RuleIn, studio: S) -> dict:
    with studio.db.write() as session:
        project = studio.project(session, project_id)
        studio.storage.require_workspace(project)
        rules.save(session, studio.layout, project, body.name, body.content, body.base_version, body.note)
    studio.library.sync_project(project_id, final=True)
    studio.bus.publish("rules", project_id=project_id)
    return project_rules(project_id, studio)


@router.post("/projects/{project_id}/rules/add", tags=["rules"])
def add_project_rule(project_id: int, body: RuleAddIn, studio: S) -> dict:
    """Adds text at the end of a rule file, for example a rule suggested in the chat."""
    with studio.db.write() as session:
        project = studio.project(session, project_id)
        studio.storage.require_workspace(project)
        rules.add(session, studio.layout, project, body.name, body.text, body.note)
    studio.library.sync_project(project_id, final=True)
    studio.bus.publish("rules", project_id=project_id)
    return project_rules(project_id, studio)


@router.get("/projects/{project_id}/rules/{name}/versions/{number}", tags=["rules"], response_class=PlainTextResponse)
def project_rule_version(project_id: int, name: str, number: int, studio: S) -> str:
    with studio.db.read() as session:
        return rules.version_text(session, studio.project(session, project_id), name, number)


# ---- global library ----


@router.get("/library", tags=["library"])
def browse_library(studio: S, path: str = "") -> dict:
    """One folder of the material that all projects share."""
    found = global_library.view(studio.layout, path)
    return {**found, "location": display_path(studio.layout.global_library / found["path"])}


@router.post("/library/folders", tags=["library"], status_code=201)
def create_library_folder(body: FolderIn, studio: S) -> dict:
    global_library.create_folder(studio.layout, body.path)
    studio.bus.publish(global_library.NAME)
    return browse_library(studio, body.path)


@router.put("/library/files", tags=["library"], status_code=201)
async def upload_to_library(request: Request, studio: S, name: str, folder: str = "") -> dict:
    """The body is the file itself. Nothing is replaced."""
    temporary, target = studio.save_shared_upload(folder, name)
    size = await _receive(request, temporary, target)
    relative = str(target.relative_to(studio.layout.global_library.resolve()))
    await asyncio.to_thread(_library_changed, studio, f"Added to the global library: {relative}")
    return {"path": relative, "size": size}


@router.post("/library/move", tags=["library"])
def move_in_library(body: LibraryMoveIn, studio: S) -> dict:
    """Moves a file or folder into another folder. `named_in` lists the rule files that still use the old path."""
    old, new = global_library.move(studio.layout, body.path, body.folder)
    _library_changed(studio, f"Moved in the global library: {old} to {new}")
    with studio.db.read() as session:
        return {"path": new, "named_in": rules.naming(session, f"{global_library.NAME}/{old}")}


@router.delete("/library/entries", tags=["library"])
def remove_from_library(path: str, studio: S) -> dict:
    """Moves a file or folder to the trash of the library."""
    target = global_library.trash(studio.layout, path)
    _library_changed(studio, f"Removed from the global library: {path}. It is in {target.parent}.")
    return {"moved_to": str(target)}


def _library_changed(studio: Studio, message: str) -> None:
    with studio.db.write() as session:
        record(session, "file", message)
    studio.bus.publish(global_library.NAME)


def _library_file(studio: Studio, path: str) -> Path:
    file = global_library.locate(studio.layout, path)
    if not file.is_file():
        raise not_found("The file")
    return file


@router.get("/library/preview", tags=["library"])
def library_preview(path: str, studio: S) -> Response:
    file, kind = _library_file(studio, path), media.kind_of(path)
    if kind not in ("image", "video", "audio"):
        raise not_found("A preview")
    if file.suffix.lower() == ".svg":
        return _file(file, media.mime_of(path))
    facts = file.stat()
    name = hashlib.sha256(path.encode()).hexdigest()[:24]
    return _thumbnail(studio, f"library-{name}-{facts.st_mtime_ns}-{facts.st_size}", file, kind, None)


@router.get("/library/content", tags=["library"])
def library_content(path: str, studio: S, download: bool = False) -> FileResponse:
    file = _library_file(studio, path)
    return _file(file, media.mime_of(path), file.name if download else None)


@router.get("/library/text", tags=["library"])
def library_text(path: str, studio: S) -> dict:
    return _text(_library_file(studio, path), path)


@router.post("/library/open", tags=["library"])
def open_library(studio: S, path: str = "") -> dict:
    """Show a folder or file of the library in the file manager of this computer."""
    target = global_library.locate(studio.layout, path)
    if not target.exists():
        raise not_found("The folder")
    open_in_file_manager(target)
    return {"opened": str(target)}


# ---- assets ----

SORTS = {"newest": Asset.updated_at.desc(), "oldest": Asset.updated_at.asc(), "name": Asset.path.asc(), "largest": Asset.size.desc()}


@router.get("/assets", tags=["assets"])
def list_assets(
    studio: S, project_id: int | None = None, kind: str | None = None, folder: str | None = None, q: str = "",
    sort: Literal["newest", "oldest", "name", "largest"] = "newest", deleted: bool = False, limit: Limit = 100, offset: Offset = 0,
) -> dict:  # fmt: skip
    with studio.db.read() as session:
        where = [Project.deleted_at.is_(None), Asset.missing_at.is_not(None) if deleted else Asset.missing_at.is_(None)]
        if project_id:
            where.append(Asset.project_id == project_id)
        if kind:
            where.append(Asset.kind.in_(kind.split(",")))
        if folder:
            where.append(Asset.path.startswith(folder.strip("/") + "/", autoescape=True))
        if q:
            where.append(Asset.path.icontains(q, autoescape=True))
        total = session.scalar(select(func.count()).select_from(Asset).join(Project).where(*where))
        rows = session.execute(select(Asset, Project.name).join(Project).where(*where).order_by(SORTS[sort], Asset.id).limit(limit).offset(offset)).all()
        return {"total": total, "assets": [{**views.asset(a), "project_name": name} for a, name in rows]}


@router.get("/projects/{project_id}/assets", tags=["assets"])
def browse(project_id: int, studio: S, path: str = "") -> dict:
    """One folder of a project: its subfolders and files."""
    with studio.db.read() as session:
        root = studio.library.root(studio.project(session, project_id))
        folder = inside(root, path)
        if not folder.is_dir():
            raise not_found("The folder")
        prefix = f"{path.strip('/')}/" if path.strip("/") else ""
        rows = session.scalars(
            select(Asset).where(Asset.project_id == project_id, Asset.missing_at.is_(None), Asset.path.startswith(prefix, autoescape=True))
            .order_by(Asset.path)
        ).all()  # fmt: skip
        counts: dict[str, list] = {}
        files = []
        for a in rows:
            rest = a.path[len(prefix) :]
            if "/" in rest:
                entry = counts.setdefault(rest.split("/")[0], [0, 0])
                entry[0] += 1
                entry[1] += a.size
            else:
                files.append(views.asset(a))
        hidden = {"logs", "revisions"} if not prefix else set()
        for child in folder.iterdir():
            if child.is_dir() and not child.is_symlink() and not child.name.startswith(".") and child.name not in hidden:
                counts.setdefault(child.name, [0, 0])
        folders = [{"name": n, "path": prefix + n, "files": c[0], "size": c[1]} for n, c in sorted(counts.items())]
        return {"path": prefix.rstrip("/"), "location": display_path(folder), "folders": folders, "files": files}


@router.get("/assets/{asset_id}", tags=["assets"])
def get_asset(asset_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        a = session.get(Asset, asset_id)
        if a is None:
            raise not_found("The file")
        project = studio.project(session, a.project_id)
        root = studio.library.root(project)
        return {**views.asset(a), "project_name": project.name, "location": display_path(root / a.path),
                "versions": views.asset_versions(session, a, root)}  # fmt: skip


def _thumbnail(studio: Studio, key: str, source: Path, kind: str, facts: dict | None) -> Response:
    file = studio.library.thumbnail(key, source, kind, facts)
    if file is None:
        raise not_found("A preview")
    return FileResponse(file, headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.get("/assets/{asset_id}/preview", tags=["assets"])
def asset_preview(asset_id: int, studio: S) -> Response:
    """A small picture of an image or video, or the waveform of an audio file."""
    with studio.db.read() as session:
        a, path = studio.asset_file(session, asset_id)
    if a.kind not in ("image", "video", "audio"):
        raise not_found("A preview")
    if path.suffix.lower() == ".svg":
        return _file(path, a.mime)
    return _thumbnail(studio, f"asset-{a.id}-{a.mtime_ns}-{a.size}", path, a.kind, a.media)


def _file(path: Path, mime: str, download: str | None = None) -> FileResponse:
    """Files made by a task are untrusted: they may be shown, but never run as part of this page."""
    active = mime in ("text/html", "application/xhtml+xml", "text/javascript", "application/javascript", "text/xml", "application/xml")
    headers = {"Cache-Control": "private, no-cache"}
    if mime != "application/pdf":  # the built-in PDF viewer does not work in a sandbox
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src 'self'"
    return FileResponse(path, media_type="text/plain; charset=utf-8" if active else mime, headers=headers, filename=download)


@router.get("/assets/{asset_id}/content", tags=["assets"])
def asset_content(asset_id: int, studio: S, version: int | None = None, download: bool = False) -> FileResponse:
    """The file itself, with Range support."""
    with studio.db.read() as session:
        a, path = studio.asset_file(session, asset_id, version)
    return _file(path, a.mime, Path(a.path).name if download else None)


@router.get("/assets/{asset_id}/text", tags=["assets"])
def asset_text(asset_id: int, studio: S, version: int | None = None) -> dict:
    with studio.db.read() as session:
        a, path = studio.asset_file(session, asset_id, version)
    return _text(path, a.path)


def _text(path: Path, name: str) -> dict:
    if not media.is_text(name):
        raise invalid("This file is not text.")
    with path.open("rb") as handle:
        data = handle.read(TEXT_LIMIT + 1)
    return {"path": name, "text": data[:TEXT_LIMIT].decode("utf-8", errors="replace"), "truncated": len(data) > TEXT_LIMIT}


@router.post("/assets/{asset_id}/versions/{number}/restore", tags=["assets"])
def restore(asset_id: int, number: int, studio: S) -> dict:
    """Copy an earlier version back under a new name."""
    return {"path": studio.restore_version(asset_id, number)}


# ---- videos ----


@router.get("/projects/{project_id}/videos", tags=["videos"])
def project_videos(project_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        studio.project(session, project_id)
        rows = session.scalars(select(VideoOutput).where(VideoOutput.project_id == project_id).order_by(VideoOutput.id.desc())).all()
        return {"videos": [views.video(studio, session, v) for v in rows]}


def _video(studio: Studio, video_id: int) -> tuple[VideoOutput, Path]:
    with studio.db.read() as session:
        video = session.get(VideoOutput, video_id)
        if video is None:
            raise not_found("The video")
        project = studio.project(session, video.project_id)
        path = studio.library.video_file(project, video)
        if path is None:
            raise StudioError("file_missing", "The file of this video version no longer exists.", status=410)
        root = studio.library.root(project)
        return video, existing_file(root, str(path.relative_to(root)))


@router.get("/videos/{video_id}", tags=["videos"])
def get_video(video_id: int, studio: S) -> dict:
    with studio.db.read() as session:
        video = session.get(VideoOutput, video_id)
        if video is None:
            raise not_found("The video")
        studio.project(session, video.project_id)
        return views.video(studio, session, video)


@router.get("/videos/{video_id}/stream", tags=["videos"])
def stream_video(video_id: int, studio: S, download: bool = False) -> FileResponse:
    """Plays or downloads this exact version. Supports Range requests, so long videos can be searched."""
    video, path = _video(studio, video_id)
    return _file(path, media.mime_of(video.path), Path(video.path).name if download else None)


@router.get("/videos/{video_id}/thumbnail", tags=["videos"])
def video_thumbnail(video_id: int, studio: S) -> Response:
    video, path = _video(studio, video_id)
    return _thumbnail(studio, f"video-{video.id}-{video.size}-{path.stat().st_mtime_ns}", path, "video", video.media)


# ---- integrations and settings ----


@router.get("/integrations", tags=["integrations"])
def integrations(studio: S) -> dict:
    return {"integrations": studio.registry.view()}


@router.get("/integrations/health", tags=["integrations"])
def integrations_health(studio: S) -> dict:
    """Checks every tool again, now."""
    return {name: h.view() for name, h in studio.registry.all_health(max_age=0).items()}


@router.put("/integrations/{name}", tags=["integrations"])
def configure_integration(name: str, body: IntegrationIn, studio: S) -> dict:
    studio.registry.configure(name, body.model_dump(exclude_unset=True, exclude={"confirm"}), body.confirm)
    with studio.db.write() as session:
        record(session, "security" if body.connector else "system", f"Integration {name} changed.")
    return {"integrations": studio.registry.view()}


@router.put("/integrations/{name}/key", tags=["integrations"])
def save_integration_key(name: str, body: KeyIn, studio: S) -> dict:
    """Checks the API key with the service and saves it. No answer of this app contains it."""
    return _set_key(studio, name, body.key)


@router.delete("/integrations/{name}/key", tags=["integrations"])
def delete_integration_key(name: str, studio: S) -> dict:
    return _set_key(studio, name, None)


def _set_key(studio: Studio, name: str, key: str | None) -> dict:
    studio.registry.set_key(name, key)
    with studio.db.write() as session:
        record(session, "security", f"The API key of {name} was {'deleted' if key is None else 'saved'}.")
    return {"integrations": studio.registry.view()}


@router.get("/settings", tags=["settings"])
def get_settings(studio: S) -> dict:
    env = studio.env
    folders = ("projects", "global_rules", "global_library", "task_data", "database", "backups", "config")
    return {
        "values": studio.preferences().model_dump(),
        "folders": {n: display_path(getattr(studio.layout, n)) for n in folders},
        "output": {**display_path(studio.output_dir()), "default": not studio.preferences().output_dir, "problem": studio.exporter.problem},
        "server": {"address": f"http://{env.host}:{env.port}", "login_required": env.require_login, "version": __version__,
                   "remote_access": env.allow_remote},
    }  # fmt: skip


@router.put("/settings", tags=["settings"])
def put_settings(body: PreferencesIn, studio: S) -> dict:
    studio.save_preferences(body.values, body.confirm)
    return get_settings(studio)


@router.post("/settings/pick-output-folder", tags=["settings"])
def pick_output_folder(studio: S) -> dict:
    """Opens the folder dialog on this computer. Nothing is saved yet."""
    return {"path": pick_folder(studio.output_dir())}


@router.post("/output-folder/open", tags=["settings"])
def open_output_folder(studio: S, project_id: int | None = None, video_id: int | None = None) -> dict:
    """Shows the output folder, the part of one project, or the copy of one video."""
    root = target = studio.output_dir()
    with studio.db.read() as session:
        if video_id:
            video = session.get(VideoOutput, video_id)
            if video is None or not video.exported_path or not (target := Path(video.exported_path)).is_file():
                raise not_found("The copy in the output folder")
        elif project_id and (folder := root / studio.project(session, project_id).dir_name).is_dir():
            target = folder
    if not target.exists():
        raise not_found("The output folder")
    open_in_file_manager(target)
    return {"opened": str(target)}


@router.get("/chats", tags=["chat"])
def list_chats(studio: S, project_id: int | None = None) -> dict:
    """The conversations about a project, or the global ones."""
    if project_id is not None:
        with studio.db.read() as session:
            studio.project(session, project_id)
    return {"chats": studio.chats.list(project_id), "usage_limits": studio.runner.usage_limits}


@router.post("/chats", tags=["chat"], status_code=201)
def new_chat(body: NewChatIn, studio: S) -> dict:
    """A conversation about a project, or about new projects and the global rules. Claude can read and answer, but not change anything."""

    def owner(session):
        return None if body.project_id is None else studio.project(session, body.project_id)

    return studio.chats.view(studio.chats.send(owner, None, body.message))


@router.get("/chats/{chat_id}", tags=["chat"])
def get_chat(chat_id: int, studio: S) -> dict:
    return studio.chats.view(chat_id)


@router.post("/chats/{chat_id}/messages", tags=["chat"], status_code=201)
def send_message(chat_id: int, body: ChatIn, studio: S) -> dict:
    def owner(session):
        project_id = studio.chats.chat(session, chat_id).project_id
        return None if project_id is None else studio.project(session, project_id)

    return studio.chats.view(studio.chats.send(owner, chat_id, body.message))


@router.post("/chats/{chat_id}/stop", tags=["chat"])
def stop_answer(chat_id: int, studio: S) -> dict:
    studio.chats.cancel(chat_id)
    return {"stopping": True}


@router.delete("/chats/{chat_id}", tags=["chat"])
def delete_chat(chat_id: int, studio: S) -> dict:
    studio.chats.delete(chat_id)
    return {"deleted": True}


@router.get("/storage", tags=["storage"])
def storage(studio: S) -> dict:
    """Free space, and where each project is. Sizes come per project, because measuring can take a while."""
    folder, problem = studio.storage.folder()
    with studio.db.read() as session:
        rows = session.scalars(select(Project).where(Project.deleted_at.is_(None)).order_by(Project.updated_at.desc())).all()
        projects = [
            {"id": p.id, "name": p.name, "archived": p.archived_at is not None, "stored": bool(p.location),
             "folder": display_path(studio.library.root(p)), "move": studio.storage.jobs.get(p.id)}
            for p in rows
        ]  # fmt: skip
    return {"disk": disks(studio.layout.projects), "store_folder": display_path(folder), "store_problem": problem, "projects": projects}


@router.get("/projects/{project_id}/storage", tags=["storage"])
def project_storage(project_id: int, studio: S) -> dict:
    return studio.storage.measure(project_id)


@router.post("/projects/{project_id}/cleanup", tags=["storage"])
def cleanup(project_id: int, body: CleanupIn, studio: S) -> dict:
    """Deletes the chosen groups for good. Each needs the digest of the list that was shown."""
    return studio.storage.clean(project_id, body.items)


@router.post("/projects/{project_id}/move", tags=["storage"], status_code=202)
def move_project(project_id: int, body: MoveIn, studio: S) -> dict:
    studio.storage.move(project_id, body.to)
    return {"move": studio.storage.jobs[project_id]}


@router.delete("/projects/{project_id}/move", tags=["storage"])
def cancel_move(project_id: int, studio: S) -> dict:
    studio.storage.cancel(project_id)
    return {"move": studio.storage.jobs[project_id]}


@router.post("/backups", tags=["settings"], status_code=201)
def backup(studio: S) -> dict:
    path = studio.db.backup("manual")
    with studio.db.write() as session:
        record(session, "system", f"Database backup created: {path.name}")
    return {"path": str(path)}


@router.post("/reconcile", tags=["settings"])
def reconcile(studio: S) -> dict:
    """Compare every project folder with the database now."""
    studio.library.sync_all()
    with studio.db.read() as session:
        roots = [studio.library.root(p) for p in session.scalars(select(Project).where(Project.deleted_at.is_(None), Project.location.is_(None)))]
    return {"projects": len(roots), "files": sum(len(scan(r)) for r in roots)}
