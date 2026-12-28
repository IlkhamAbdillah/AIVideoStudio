"""Where the disk space goes: sizes, cleaning up, and moving a project to a Windows drive and back.

Nothing is removed without the user choosing it. A clean-up only deletes the exact files that were shown. A move
copies everything, reads the copy back, and removes the original only after that.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import threading
from collections import defaultdict
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .activity import record
from .config import Layout
from .db import Database
from .errors import StudioError, conflict, invalid, not_found
from .events import EventBus
from .library import Library
from .media import kind_of
from .models import Asset, AssetVersion, Project, Task, VideoOutput
from .paths import FORMAT_DIRS, WORKSPACE, display_path, linux_path, on_wsl, project_root, write_atomic
from .runner import FINISHED, Runner

log = logging.getLogger("avs.storage")
CACHES = {"node_modules", "__pycache__", "venv", ".venv", "cache", ".cache", "tmp"}
MANY_FRAMES = 24  # this many pictures in one folder of work/ are frames of an animation
MANIFEST = ".versions/moved.json"
FOLDER = "Project files"
CATEGORIES = ("drafts", "frames", "caches", "temporary", "versions")


class Cancelled(Exception):
    pass


def _walk(root: Path) -> tuple[dict[str, os.stat_result], list[str]]:
    """Every file and link below `root`, hidden ones too, and every folder. Links are not followed."""
    files, folders, stack = {}, [], [""]
    while stack:
        prefix = stack.pop()
        with os.scandir(root / prefix) as entries:
            for entry in entries:
                relative = prefix + entry.name
                if entry.is_dir(follow_symlinks=False):
                    folders.append(relative)
                    stack.append(relative + "/")
                else:
                    files[relative] = entry.stat(follow_symlinks=False)
    return files, folders


def _remove_tree(path: Path) -> None:
    def writable(function, name, _error):  # Windows refuses to delete write-protected files
        os.chmod(name, stat.S_IRWXU)  # noqa: PTH101
        function(name)

    shutil.rmtree(path, onexc=writable)


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


# ---- disks ----

_wsl_disk: Path | None = None


def wsl_disk() -> Path | None:
    """The file on Windows that holds this Linux disk. It grows with its content but does not shrink by itself."""
    global _wsl_disk
    name, shell = os.environ.get("WSL_DISTRO_NAME", ""), shutil.which("powershell.exe")
    if _wsl_disk is None and on_wsl() and shell and re.fullmatch(r"[\w.-]+", name):
        script = (
            "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-ChildItem HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Lxss | "
            f"ForEach-Object {{ Get-ItemProperty $_.PSPath }} | Where-Object {{ $_.DistributionName -eq '{name}' }} | ForEach-Object {{ $_.BasePath }}"
        )
        try:
            done = subprocess.run([shell, "-NoProfile", "-Command", script], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=20, stdin=subprocess.DEVNULL)  # fmt: skip
            base = done.stdout.strip().removeprefix("\\\\?\\")
            if base and (found := Path(linux_path(base)) / "ext4.vhdx").is_file():
                _wsl_disk = found
        except (OSError, subprocess.TimeoutExpired):
            pass
    return _wsl_disk


def disks(folder: Path) -> dict:
    """The space that is really left for `folder`. Under WSL the Linux disk reports its maximum size, not what Windows has."""
    usage = shutil.disk_usage(folder)
    out = {"free": usage.free, "total": usage.total, "drive": None, "wsl_disk": None}
    parts = folder.resolve().parts
    if on_wsl() and len(parts) > 2 and parts[1] == "mnt" and len(parts[2]) == 1:
        out["drive"] = f"{parts[2].upper()}:"
    elif disk := wsl_disk():
        host = shutil.disk_usage(disk.parent)
        out |= {"free": min(usage.free, host.free), "total": host.total, "drive": f"{disk.parts[2].upper()}:"}
        out["wsl_disk"] = {"path": display_path(disk)["windows_path"], "size": disk.stat().st_size, "used": usage.used}
    return out


# ---- the service ----


class Storage:
    def __init__(self, layout: Layout, db: Database, bus: EventBus, library: Library, runner: Runner, output_dir: Callable[[], Path]) -> None:
        self.layout, self.db, self.bus, self.library, self.runner, self.output_dir = layout, db, bus, library, runner, output_dir
        self.chatting: Callable[[int], bool] = lambda project_id: False  # set by the studio
        self.jobs: dict[int, dict] = {}
        self._cancel: dict[int, threading.Event] = {}
        self._threads: dict[int, threading.Thread] = {}
        self.journals = layout.task_data / "moves"

    # ---- keeping others away ----

    def require_workspace(self, project: Project) -> None:
        """Changes are only possible while the project is in the workspace and nobody moves or cleans it."""
        if project.id in self.library.paused:
            raise conflict("This project is being moved or cleaned up.", "Wait until that has finished.", "project_busy")
        if project.location:
            raise conflict("This project is stored on another drive.", "Move it back under Storage before changing it.", "project_stored")

    @contextmanager
    def _alone(self, project_id: int, *, stored: bool | None = False):
        """New tasks check `paused` inside their own write, so either the task or this comes first, never both."""
        with self.db.write() as session:
            project = session.get(Project, project_id)
            if project is None or project.deleted_at:
                raise not_found("The project")
            if project_id in self.library.paused:
                raise conflict("This project is already being moved or cleaned up.", code="project_busy")
            if stored is not None and bool(project.location) != stored:
                raise conflict("This project is stored on another drive." if project.location else "This project is already in the workspace.")
            waiting = session.scalar(select(func.count()).select_from(Task).where(Task.project_id == project_id, Task.status.not_in(FINISHED)))
            if waiting or any(r.project_id == project_id for r in list(self.runner.running.values())):
                raise conflict("This project has tasks that are queued or running.", "Wait for them or cancel them first.")
            if self.chatting(project_id):
                raise conflict("Claude is still answering in the chat of this project.", "Wait for the answer or stop it first.")
            self.library.paused.add(project_id)
        try:
            yield project
        finally:
            self.library.paused.discard(project_id)

    # ---- sizes and cleaning up ----

    def _groups(self, session: Session, project: Project) -> tuple[dict, dict[str, dict[Path, os.stat_result]]]:
        root = project_root(self.layout, project)
        files, _ = _walk(root)
        current = set(session.scalars(
            select(AssetVersion.stored_path).join(Asset, Asset.id == AssetVersion.asset_id)
            .where(Asset.project_id == project.id, Asset.missing_at.is_(None), AssetVersion.number == Asset.version)
        ))  # fmt: skip
        drafts = set(session.scalars(select(VideoOutput.stored_path).where(VideoOutput.project_id == project.id, VideoOutput.kind == "render")))
        pictures: dict[str, int] = defaultdict(int)
        for name in files:
            if name.startswith("work/") and kind_of(name) == "image":
                pictures[str(PurePosixPath(name).parent)] += 1
        groups: dict[str, dict[Path, os.stat_result]] = {key: {} for key in CATEGORIES}
        for name, info in files.items():
            if key := self._category(name, current, drafts, pictures):
                groups[key][root / name] = info
        for task_id in session.scalars(select(Task.id).where(Task.project_id == project.id)):
            for folder in (self.layout.task_data / f"task-{task_id:06d}").glob("attempt-*/tmp"):
                groups["temporary"] |= {folder / name: info for name, info in _walk(folder)[0].items()}
        # The temporary files are not in the project folder, so they are not part of its size.
        unique = {info.st_ino: info.st_size for info in files.values()}
        temporary = {info.st_ino: info.st_size for info in groups["temporary"].values()}
        return {"size": sum(unique.values()), "temporary": sum(temporary.values()), "files": len(files)}, groups

    @staticmethod
    def _category(name: str, current: set, drafts: set, pictures: dict[str, int]) -> str | None:
        parts = PurePosixPath(name).parts
        if name.startswith((".versions/files/", ".versions/large/")):
            return None if name in current else "versions"
        if name in drafts:
            return "drafts"
        if parts[0] in FORMAT_DIRS.values() and len(parts) > 2 and parts[1] == "renders":
            return "drafts"
        made = parts[0] == "work" or parts[:2] == ("assets", "animations") or parts[:2] in {(d, "scenes") for d in FORMAT_DIRS.values()}
        if not made:
            return None
        if CACHES & set(parts[:-1]):
            return "caches"
        if "frames" in parts[:-1] or pictures.get(str(PurePosixPath(name).parent), 0) >= MANY_FRAMES:
            return "frames"
        return None

    @staticmethod
    def _summary(key: str, group: dict[Path, os.stat_result], root: Path) -> dict:
        links: dict[int, int] = defaultdict(int)
        for info in group.values():
            links[info.st_ino] += 1
        freed = sum({i.st_ino: i.st_size for i in group.values() if links[i.st_ino] >= i.st_nlink}.values())
        folders: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for path, info in group.items():
            where = str(path.parent.relative_to(root)) if path.is_relative_to(root) else "temporary files of tasks"
            if key == "versions":
                where = "kept versions"
            elif key == "caches":  # one line for all of node_modules
                parts = PurePosixPath(where).parts
                where = "/".join(parts[: next(n for n, p in enumerate(parts) if p in CACHES) + 1])
            folders[where][0] += 1
            folders[where][1] += info.st_size
        listing = "\n".join(sorted(f"{p}|{i.st_size}|{i.st_mtime_ns}" for p, i in group.items()))
        biggest = sorted(folders.items(), key=lambda item: -item[1][1])
        return {"key": key, "files": len(group), "size": freed, "digest": hashlib.sha256(listing.encode()).hexdigest(),
                "folders": [{"path": p, "files": n, "size": s} for p, (n, s) in biggest[:8]], "more_folders": max(0, len(biggest) - 8)}  # fmt: skip

    def measure(self, project_id: int) -> dict:
        with self.db.read() as session:
            project = session.get(Project, project_id)
            if project is None or project.deleted_at:
                raise not_found("The project")
            root = project_root(self.layout, project)
            if not root.is_dir():
                raise StudioError("folder_missing", f"The folder {root} cannot be reached.", status=404, hint="Check that the drive is connected.")
            try:
                total, groups = self._groups(session, project)
            except OSError:
                raise conflict("The files are changing right now.", "Try again in a moment.") from None
            stored = bool(project.location)
        return total | {"cleanable": [] if stored else [self._summary(k, g, root) for k, g in groups.items() if g]}

    def clean(self, project_id: int, chosen: dict[str, str]) -> dict:
        """`chosen`: category -> digest of the list the user saw. Anything else is refused."""
        with self._alone(project_id):
            with self.db.read() as session:
                project = session.get(Project, project_id)
                root = project_root(self.layout, project)
                _, groups = self._groups(session, project)
            for key, digest in chosen.items():
                if key not in groups or self._summary(key, groups[key], root)["digest"] != digest:
                    raise conflict("The files have changed since you looked.", "Check the list again.", "files_changed")
            before = shutil.disk_usage(self.layout.projects).free
            keep = {root / name for name in WORKSPACE} | {root / d for d in (*FORMAT_DIRS.values(), "work", "assets", ".versions")}
            count, failed = 0, 0
            for key in chosen:
                parents: set[Path] = set()
                for path in groups[key]:
                    try:
                        path.unlink()
                        count += 1
                        parents.add(path.parent)
                    except OSError as error:
                        failed += 1
                        log.warning("could not delete %s: %s", path, error)
                for folder in sorted(parents, key=lambda p: -len(p.parts)):
                    while folder not in keep and folder.is_relative_to(root) and folder != root:
                        try:
                            folder.rmdir()  # only when empty
                        except OSError:
                            break
                        folder = folder.parent
            with self.db.write() as session:
                names = ", ".join(sorted(chosen))
                record(session, "file", f"Cleaned up ({names}): {count} files deleted.", level="warning", project_id=project_id)
        self.library.sync_project(project_id, final=True)
        self.bus.publish("project", project_id=project_id)
        return {"deleted": count, "failed": failed, "freed": max(0, shutil.disk_usage(self.layout.projects).free - before)}

    # ---- moving ----

    def folder(self) -> tuple[Path, str | None]:
        """Where stored projects go, and why that is not possible right now."""
        target = self.output_dir() / FOLDER
        try:
            device = self.output_dir().stat().st_dev
        except OSError:
            return target, "The output folder cannot be reached."
        if device == self.layout.projects.stat().st_dev:
            return target, "The output folder is on the same disk as the projects, so moving would not free any space."
        return target, None

    def move(self, project_id: int, to: str) -> None:
        """Starts the move. Progress is in `jobs`."""
        outward = to == "storage"
        target, problem = self.folder()
        if outward and problem:
            raise invalid(problem, "Choose an output folder on a Windows drive in Settings.")
        self.library.sync_project(project_id, final=True)
        guard = self._alone(project_id, stored=not outward)
        project = guard.__enter__()
        try:
            source = project_root(self.layout, project)
            if not source.is_dir():
                raise StudioError("folder_missing", f"The folder {source} cannot be reached.", status=404, hint="Check that the drive is connected.")
            dest = (target if outward else self.layout.projects) / project.dir_name
            if dest.exists():
                raise conflict(f"{dest} already exists.", "Move or rename that folder first.")
            self.jobs[project_id] = {"to": to, "phase": "counting", "done": 0, "total": 0, "files": 0, "error": None, "active": True}
            self._cancel[project_id] = threading.Event()
            thread = threading.Thread(target=self._move, args=(guard, project, source, dest, outward), name=f"move-{project_id}", daemon=True)
            self._threads[project_id] = thread
            thread.start()
        except BaseException:
            guard.__exit__(None, None, None)
            raise

    def cancel(self, project_id: int) -> None:
        job = self.jobs.get(project_id)
        if not job or not job["active"] or job["phase"] == "finishing":
            raise conflict("There is no move that can be cancelled.")
        self._cancel[project_id].set()

    def stop(self) -> None:
        for event in self._cancel.values():
            event.set()
        for thread in self._threads.values():
            thread.join(timeout=30)

    def _move(self, guard, project: Project, source: Path, dest: Path, outward: bool) -> None:
        job, staging = self.jobs[project.id], dest.with_name(f".moving-{dest.name}")
        journal = self.journals / f"{project.id}.json"
        try:
            write_atomic(journal, json.dumps({"source": str(source), "dest": str(dest)}))
            dest.parent.mkdir(parents=True, exist_ok=True)
            if staging.exists():
                _remove_tree(staging)
            manifest = self._copy_tree(job, self._cancel[project.id], source, staging, outward)
            job["phase"] = "finishing"
            old = source.with_name(f".moved-{source.name}")
            source.rename(old)
            staging.rename(dest)
            with self.db.write() as session:
                row = session.get(Project, project.id)
                row.location = str(dest) if outward else None
                if not outward:
                    self._adopt(session, row, dest, manifest)
                where = display_path(dest)["windows_path"] or dest
                record(session, "project", f"Project “{row.name}” moved to {where}.", project_id=project.id)
            _remove_tree(old)
            journal.unlink(missing_ok=True)
            job["phase"] = "done"
        except Cancelled:
            job["error"] = "Cancelled. Nothing was changed."
            self.recover_one(journal)
        except Exception as error:
            log.exception("moving project %s failed", project.id)
            job["error"] = getattr(error, "message", None) or f"{type(error).__name__}: {error}"
            try:
                self.recover_one(journal)
            except Exception:
                log.exception("the interrupted move of project %s will be repaired at the next start", project.id)
        finally:
            job["active"] = False
            guard.__exit__(None, None, None)
            if not outward:
                self.library.sync_project(project.id, final=True)
            self.bus.publish("project", project_id=project.id)

    def _copy_tree(self, job: dict, cancel: threading.Event, source: Path, target: Path, outward: bool) -> dict:
        files, folders = _walk(source)
        files.pop(MANIFEST, None)
        old = {}
        if not outward and (source / MANIFEST).is_file():
            old = json.loads((source / MANIFEST).read_text("utf-8"))
        size = sum({i.st_ino: i.st_size for i in files.values()}.values())
        free = disks(target.parent)["free"]
        if free < size * 1.05 + 200 * 1024**2:
            raise invalid(f"There is not enough space: {size / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free.")
        lower = defaultdict(list)
        for name in (*files, *folders):
            lower[name.lower()].append(name)
        if outward and (twins := next((n for n in lower.values() if len(n) > 1), None)):
            raise invalid(f"Windows cannot keep {twins[0]} and {twins[1]} apart.", "Rename one of them.")
        job |= {"phase": "copying", "total": size * 2, "files": len(files)}  # every byte is written once and read back once

        def step(amount: int) -> None:
            job["done"] += amount
            if cancel.is_set():
                raise Cancelled

        target.mkdir()
        for name in sorted(folders):
            (target / name).mkdir()
        first: dict[int, str] = {}
        sums: dict[str, str] = {}
        for name, info in files.items():
            step(0)
            path = target / name
            if stat.S_ISLNK(info.st_mode):
                path.symlink_to((source / name).readlink())
                continue
            if not stat.S_ISREG(info.st_mode):
                raise invalid(f"{name} is not an ordinary file.", "Remove it first.")
            if info.st_ino in first:  # a kept version shares its content with the file
                try:
                    os.link(target / first[info.st_ino], path)
                    continue
                except OSError:
                    pass
            digest = hashlib.sha256()
            with (source / name).open("rb") as reader, path.open("xb") as writer:
                while chunk := reader.read(4 << 20):
                    writer.write(chunk)
                    digest.update(chunk)
                    step(len(chunk) if info.st_ino not in first else 0)
                writer.flush()
                if outward:
                    os.fsync(writer.fileno())
            first.setdefault(info.st_ino, name)
            sums[name] = digest.hexdigest()
        if not outward:
            os.sync()
        job["phase"] = "checking"
        for name, digest in sums.items():
            if _digest(target / name) != digest:
                raise StudioError("copy_damaged", f"The copy of {name} is not identical. The original was kept.", status=500)
            step(files[name].st_size if first.get(files[name].st_ino) == name else 0)
        again, _ = _walk(source)
        again.pop(MANIFEST, None)
        if {n: (i.st_size, i.st_mtime_ns) for n, i in again.items()} != {n: (i.st_size, i.st_mtime_ns) for n, i in files.items()}:
            raise conflict("Files changed during the move. The original was kept.", "Close programs that use this project and try again.")

        # Windows drives keep neither permissions nor exact times, so both are written down and restored on the way back.
        manifest = {}
        for name, info in files.items():
            path = target / name
            if stat.S_ISLNK(info.st_mode):
                continue
            mode, mtime = stat.S_IMODE(info.st_mode), info.st_mtime_ns
            unchanged = False
            if not outward:
                known = old.get(name)
                unchanged = bool(known) and known["size"] == info.st_size and known["stored"] == int(info.st_mtime)
                mode, mtime = (known["mode"] if known else 0o644), (known["mtime"] if unchanged else mtime)
                path.chmod(mode)
            os.utime(path, ns=(mtime, mtime))
            manifest[name] = {"mode": mode, "mtime": mtime, "size": info.st_size, "stored": mtime // 10**9, "unchanged": unchanged}
        if outward:
            write_atomic(target / MANIFEST, json.dumps(manifest))
            for name, facts in manifest.items():  # some drives round differently
                facts["stored"] = int((target / name).stat().st_mtime)
            write_atomic(target / MANIFEST, json.dumps(manifest))
        return manifest

    def _adopt(self, session: Session, project: Project, root: Path, manifest: dict) -> None:
        """The files have new inodes now. Without this, every file would look new and every video like another version."""
        inodes: dict[str, tuple[int, int]] = {}
        for asset in session.scalars(select(Asset).where(Asset.project_id == project.id, Asset.missing_at.is_(None))):
            if manifest.get(asset.path, {}).get("unchanged"):
                info = (root / asset.path).stat()
                inodes[asset.path] = (asset.inode, info.st_ino)
                asset.inode, asset.mtime_ns = info.st_ino, info.st_mtime_ns
        for video in session.scalars(select(VideoOutput).where(VideoOutput.project_id == project.id)):
            before, after = inodes.get(video.path, (None, None))
            video.inode = after if before == video.inode else 0
        # Names in large/ start with the inode, by which a rewritten file is recognised.
        renamed: dict[str, str] = {}
        query = select(AssetVersion).join(Asset, Asset.id == AssetVersion.asset_id)
        for version in session.scalars(query.where(Asset.project_id == project.id, AssetVersion.stored_path.like(".versions/large/%"))):
            name = version.stored_path
            if name not in renamed:
                path = root / name
                renamed[name] = name
                if path.is_file():
                    new = path.with_name(f"{path.stat().st_ino}-{path.name.split('-', 1)[1]}")
                    if not new.exists():
                        path.rename(new)
                        renamed[name] = str(new.relative_to(root))
            version.stored_path = renamed[name]

    # ---- after a crash ----

    def recover(self) -> None:
        for journal in sorted(self.journals.glob("*.json")) if self.journals.is_dir() else []:
            try:
                self.recover_one(journal)
            except Exception:
                log.exception("the interrupted move in %s could not be repaired", journal.name)

    def recover_one(self, journal: Path) -> None:
        """The database says which copy counts. The other one is removed, or the original gets its name back."""
        if not journal.is_file():
            return
        data = json.loads(journal.read_text("utf-8"))
        source, dest = Path(data["source"]), Path(data["dest"])
        with self.db.read() as session:
            project = session.get(Project, int(journal.stem))
            here = project_root(self.layout, project)
        staging, old = dest.with_name(f".moving-{dest.name}"), source.with_name(f".moved-{source.name}")
        if here == dest:
            if not dest.is_dir():
                raise OSError(f"{dest} cannot be reached")
            leftovers = [old]
        else:
            if old.is_dir() and not source.exists():
                old.rename(source)
            if not source.is_dir():
                raise OSError(f"{source} cannot be reached")
            if not dest.parent.is_dir() and dest.parent.parent.is_dir():
                leftovers = []
            elif not dest.parent.is_dir():
                raise OSError(f"{dest.parent} cannot be reached")
            else:
                leftovers = [staging, dest]
        for path in leftovers:
            if path.is_dir():
                _remove_tree(path)
        journal.unlink(missing_ok=True)
