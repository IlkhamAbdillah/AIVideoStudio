"""Keeps the asset and video tables in step with the project folders.

The filesystem is the source of truth. `sync_project` compares a folder with
the database and records what is new, changed or gone. The watcher calls it soon
after a change, a timer calls it as a fallback, and the runner calls it around
every task.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import media, rules
from .activity import record
from .config import Layout, Preferences
from .db import Database
from .events import EventBus
from .models import Asset, AssetVersion, Project, VideoOutput, now
from .paths import FORMAT_DIRS, project_root, scan

log = logging.getLogger("avs.library")
SETTLE_SECONDS = 1.0
KEEP_VERSIONS = 50


def written_now(paths: list[Path]) -> set[Path]:
    """Files that one of the user's processes has open for writing (Linux only)."""
    wanted: dict[tuple[int, int], Path] = {}
    for path in paths:
        try:
            info = path.stat()
            wanted[info.st_dev, info.st_ino] = path
        except OSError:
            continue
    busy: set[Path] = set()
    if not wanted or not os.path.isdir("/proc/self/fd"):
        return busy
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            for fd in os.scandir(f"/proc/{pid}/fd"):
                try:
                    info = os.stat(fd.path)
                    if (path := wanted.get((info.st_dev, info.st_ino))) is None:
                        continue
                    flags = Path(f"/proc/{pid}/fdinfo/{fd.name}").read_text().split("flags:")[1].split()[0]
                    if int(flags, 8) & os.O_ACCMODE != os.O_RDONLY:
                        busy.add(path)
                except (OSError, IndexError, ValueError):
                    continue
        except OSError:
            continue
    return busy


def video_slot(relative: str) -> tuple[str, str] | None:
    """('long', 'final') for a video in long_form/final_video, and so on."""
    parts = PurePosixPath(relative).parts
    if len(parts) < 3 or media.kind_of(relative) != "video":
        return None
    for name, folder in FORMAT_DIRS.items():
        if parts[0] == folder and parts[1] in ("final_video", "renders"):
            return name, "final" if parts[1] == "final_video" else "render"
    return None


class Library:
    def __init__(self, layout: Layout, db: Database, bus: EventBus, preferences: Callable[[], Preferences]) -> None:
        self.layout, self.db, self.bus, self.preferences = layout, db, bus, preferences
        self._locks: dict[int, threading.RLock] = defaultdict(threading.RLock)
        self._thumb_lock = threading.Semaphore(3)
        self.paused: set[int] = set()  # projects that are being moved or cleaned up
        self.on_video: Callable[[], None] = lambda: None  # set by the exporter
        # Set by the runner: which running task may have written this path.
        self.owner_of: Callable[[int, str], int | None] = lambda project_id, path: None

    def root(self, project: Project) -> Path:
        return project_root(self.layout, project)

    def sync_project(self, project_id: int, *, final: bool = False) -> bool:
        """Returns False when some files were still being written and another look is needed."""
        with self._locks[project_id]:
            with self.db.read() as session:
                project = session.get(Project, project_id)
                if project is None or project.deleted_at or project.location or project_id in self.paused:
                    return True  # a stored project does not change, and looking through a Windows drive is slow
                root = self.root(project)
                known = {
                    a.path: (a.size, a.mtime_ns, a.inode, a.missing_at is not None)
                    for a in session.scalars(select(Asset).where(Asset.project_id == project_id))
                }
            if not root.is_dir():
                return True
            disk = scan(root)
            changed = [p for p, facts in disk.items() if known.get(p) != (*facts, False)]
            gone = [p for p, facts in known.items() if not facts[3] and p not in disk]
            if not changed and not gone:
                return True
            unsettled: set[str] = set()
            if not final:
                fresh = time.time_ns() - int(SETTLE_SECONDS * 1e9)
                unsettled = {p for p in changed if disk[p][1] > fresh}
                big = [root / p for p in changed if p not in unsettled and media.kind_of(p) in ("video", "audio")]
                unsettled |= {str(p.relative_to(root)) for p in written_now(big)}
            ready = [p for p in changed if p not in unsettled]
            prepared = {p: self._prepare(root, p, disk[p]) for p in ready}
            videos: list[tuple[str, str, int]] = []
            if ready or gone:
                with self.db.write() as session:
                    self._store(session, project_id, prepared, gone, videos)
                self.bus.publish("assets", project_id=project_id)
            if videos:
                self.bus.publish("videos", project_id=project_id)
                self.on_video()
            return not unsettled

    def _prepare(self, root: Path, relative: str, facts: tuple[int, int, int]) -> dict:
        """Slow work on one file, done before the database is locked."""
        path, kind = root / relative, media.kind_of(relative)
        out = {"facts": facts, "kind": kind, "media": None, "sha256": None, "stored": None}
        if kind in ("image", "audio", "video") and not relative.lower().endswith(".svg"):
            out["media"] = media.probe(path)
        limit = self.preferences().version_copy_limit_mb * 1024 * 1024
        try:
            if facts[0] <= limit:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                out["sha256"] = digest
                blob = root / ".versions" / "files" / digest[:2] / digest
                if not blob.exists():
                    blob.parent.mkdir(parents=True, exist_ok=True)
                    temporary = blob.with_name(f"{digest}.{threading.get_ident()}.part")
                    shutil.copyfile(path, temporary)
                    temporary.replace(blob)
                out["stored"] = str(blob.relative_to(root))
            elif not video_slot(relative):
                # Too large to copy. A hard link costs no space and survives deletion or replacement.
                out["stored"] = self._link(root, path, f"large/{facts[2]}-{facts[1]}{path.suffix}")
        except OSError as error:
            log.warning("could not keep a version of %s: %s", relative, error)
        return out

    @staticmethod
    def _link(root: Path, path: Path, name: str) -> str | None:
        target = root / ".versions" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(path, target, follow_symlinks=False)
        except FileExistsError:
            pass
        except OSError:
            return None
        return str(target.relative_to(root))

    def _store(self, session: Session, project_id: int, prepared: dict, gone: list[str], videos: list) -> None:
        project = session.get(Project, project_id)
        root = self.root(project)
        created, modified = [], []
        for path, info in prepared.items():
            size, mtime_ns, inode = info["facts"]
            task_id = self.owner_of(project_id, path)
            asset = session.scalar(select(Asset).where(Asset.project_id == project_id, Asset.path == path))
            if asset is None:
                asset = Asset(project_id=project_id, path=path, version=0, created_at=now())
                session.add(asset)
                created.append(path)
            else:
                (created if asset.missing_at else modified).append(path)
            same = asset.version and self._same_content(session, asset, info)
            asset.kind, asset.mime, asset.media = info["kind"], media.mime_of(path), info["media"]
            if not same and inode == asset.inode:
                self._forget_overwritten(session, project_id, inode)
            asset.size, asset.mtime_ns, asset.inode = size, mtime_ns, inode
            asset.missing_at, asset.updated_at = None, now()
            if not same:
                asset.version, asset.task_id = asset.version + 1, task_id
                session.flush()
                session.add(
                    AssetVersion(asset_id=asset.id, number=asset.version, size=size, sha256=info["sha256"],
                                 stored_path=info["stored"], task_id=task_id)
                )  # fmt: skip
                self._trim_versions(session, asset.id)
            session.flush()
            if (slot := video_slot(path)) and (info["media"] or {}).get("width"):
                if video := self._register_video(session, root, asset, slot, task_id):
                    videos.append(video)
        for path in gone:
            asset = session.scalar(select(Asset).where(Asset.project_id == project_id, Asset.path == path))
            asset.missing_at = now()
        for verb, paths in (("New", created), ("Changed", modified), ("Deleted", gone)):
            for path in paths[:20]:
                record(session, "file", f"{verb}: {path}", project_id=project_id, task_id=self.owner_of(project_id, path),
                       level="warning" if verb == "Deleted" else "info", path=path, change=verb.lower())  # fmt: skip
            if len(paths) > 20:
                record(session, "file", f"{verb}: {len(paths) - 20} more files", project_id=project_id)

    @staticmethod
    def _same_content(session: Session, asset: Asset, info: dict) -> bool:
        latest = session.scalar(select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.number == asset.version))
        if latest is None:
            return False
        if latest.sha256 and info["sha256"]:
            return latest.sha256 == info["sha256"]
        return (asset.size, asset.mtime_ns) == info["facts"][:2]

    @staticmethod
    def _forget_overwritten(session: Session, project_id: int, inode: int) -> None:
        """A large file was rewritten in place, so earlier hard links now show the new content."""
        for old in session.scalars(
            select(AssetVersion).join(Asset, Asset.id == AssetVersion.asset_id).where(
                Asset.project_id == project_id, AssetVersion.stored_path.like(f".versions/large/{inode}-%")
            )
        ):  # fmt: skip
            old.stored_path = None

    @staticmethod
    def _trim_versions(session: Session, asset_id: int) -> None:
        # Rows only: stored content may be shared, and removing user data is not this function's job.
        old = session.scalars(
            select(AssetVersion).where(AssetVersion.asset_id == asset_id).order_by(AssetVersion.number.desc()).offset(KEEP_VERSIONS)
        )  # fmt: skip
        for version in old:
            session.delete(version)

    def _register_video(self, session: Session, root: Path, asset: Asset, slot: tuple[str, str], task_id) -> tuple | None:
        name, kind = slot
        line = (VideoOutput.project_id == asset.project_id, VideoOutput.format == name, VideoOutput.kind == kind)
        previous = session.scalar(select(VideoOutput).where(*line, VideoOutput.path == asset.path).order_by(VideoOutput.version.desc()))
        if previous and previous.inode == asset.inode:  # rewritten in place, or only touched
            previous.media, previous.size = asset.media, asset.size
            return name, kind, previous.version
        version = (session.scalar(select(func.max(VideoOutput.version)).where(*line)) or 0) + 1
        source = root / asset.path
        stored = self._link(root, source, f"videos/{FORMAT_DIRS[name]}/{kind}-v{version:03d}-{asset.inode}{source.suffix}")
        if kind == "final":
            try:
                source.chmod(0o444)  # later renders must use a new file instead of overwriting this one
            except OSError as error:
                log.warning("could not protect %s: %s", asset.path, error)
        session.add(
            VideoOutput(project_id=asset.project_id, asset_id=asset.id, task_id=task_id, format=name, kind=kind,
                        version=version, path=asset.path, stored_path=stored, inode=asset.inode, size=asset.size,
                        media=asset.media)
        )  # fmt: skip
        label = "Final video" if kind == "final" else "Draft render"
        record(session, "file", f"{label} v{version} registered for {name}-form: {asset.path}",
               project_id=asset.project_id, task_id=task_id)  # fmt: skip
        return name, kind, version

    def video_file(self, project: Project, video: VideoOutput) -> Path | None:
        """The exact file of this version: the kept copy first, then the original path if it is still the same."""
        root = self.root(project)
        if video.stored_path and (kept := root / video.stored_path).is_file():
            return kept
        current = root / video.path
        try:
            return current if current.stat().st_ino == video.inode else None
        except OSError:
            return None

    def thumbnail(self, key: str, source: Path, kind: str, facts: dict | None) -> Path | None:
        """Created on first use and kept. `key` must change when the content does."""
        target = self.layout.thumbs / f"{key}{'.png' if kind == 'audio' else '.jpg'}"
        if target.is_file():
            return target
        failed = target.with_suffix(".failed")
        if failed.exists():
            return None
        with self._thumb_lock:
            if target.is_file() or media.thumbnail(source, target, kind, facts):
                return target
        failed.touch()
        return None

    def sync_all(self) -> None:
        with self.db.read() as session:
            ids = list(session.scalars(select(Project.id).where(Project.deleted_at.is_(None), Project.location.is_(None))))
        self.sync_rules(None)
        for project_id in ids:
            try:
                self.sync_rules(project_id)
                self.sync_project(project_id)
            except Exception:
                log.exception("reconciliation failed for project %s", project_id)

    def sync_rules(self, project_id: int | None) -> None:
        with self.db.read() as session:
            project = session.get(Project, project_id) if project_id else None
            if project_id and (project is None or project.deleted_at or project.location or project_id in self.paused):
                return
            view = {r["name"]: r["content"] for r in rules.view(session, self.layout, project)}
        root = rules.root_of(self.layout, project)
        if project and not root.is_dir():
            return
        try:
            unchanged = all(view.get(d.name) == (root / d.path).read_text("utf-8", errors="replace") for d in rules.definitions(project))
        except OSError:
            unchanged = False
        if not unchanged:
            with self.db.write() as session:
                rules.ensure(session, self.layout, session.get(Project, project_id) if project_id else None)
            self.bus.publish("rules", project_id=project_id)
