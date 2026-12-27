"""Copies finished videos to the output folder the user chose. Project folders stay where they are.

The copy runs in its own thread, because the folder may be slow (a Windows drive) or temporarily away.
Existing files there are never replaced or deleted, and a copy the user removes is not made again.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select

from .activity import record
from .config import Layout
from .db import Database
from .errors import invalid
from .events import EventBus
from .library import Library
from .models import Project, VideoOutput
from .paths import linux_path

log = logging.getLogger("avs.exporter")
FOLDERS = {"long": "Long-form", "short": "Short-form"}


def check_output_dir(raw: str, layout: Layout) -> Path:
    """Accepts Windows and Linux paths. Creates the folder if it does not exist."""
    path = Path(linux_path(raw))
    if not path.is_absolute():
        raise invalid(f"{raw} is not a full path.", r"For example C:\Users\me\Videos or /home/me/videos.")
    if re.match(r"^/mnt/[a-z]$", str(path)) or path == Path("/"):
        raise invalid("Choose a folder, not a whole drive.")
    path = path.resolve()
    for private in (layout.projects, layout.global_rules, layout.global_library, layout.task_data, layout.database, layout.config):
        if path.is_relative_to(private) or private.is_relative_to(path):
            raise invalid(f"{raw} is used by the app itself.", "Choose another folder.")
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path, prefix=".avs-check-"):
            pass
    except OSError as error:
        raise invalid(f"{raw} cannot be used: {error.strerror}.", "Check that the drive exists and that you may write there.") from None
    return path


class Exporter:
    def __init__(self, layout: Layout, db: Database, bus: EventBus, library: Library, folder: Callable[[], Path]) -> None:
        self.layout, self.db, self.bus, self.library, self.folder = layout, db, bus, library, folder
        self.problem: str | None = None
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        library.on_video = self.wake

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="exporter", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self._export_all()
            except Exception:
                log.exception("copying finished videos failed")
            self._wake.wait(timeout=60)

    def _export_all(self) -> None:
        with self.db.read() as session:
            rows = session.execute(
                select(VideoOutput, Project).join(Project)
                .where(VideoOutput.kind == "final", VideoOutput.exported_path.is_(None), Project.deleted_at.is_(None)).order_by(VideoOutput.id)
            ).all()  # fmt: skip
        problem = None
        for video, project in rows:
            source = self.library.video_file(project, video)
            if source is None or self._stop.is_set():
                continue
            try:
                target = self._copy(source, check_output_dir(str(self.folder()), self.layout) / project.dir_name / FOLDERS[video.format], Path(video.path).name)
            except Exception as error:  # tried again in a minute
                problem = str(getattr(error, "message", None) or getattr(error, "strerror", None) or error)
                if problem != self.problem:
                    log.warning("could not copy %s: %s", video.path, problem)
                    with self.db.write() as session:
                        record(session, "file", f"Could not copy {Path(video.path).name} to the output folder: {problem}", level="warning",
                               project_id=project.id, task_id=video.task_id)  # fmt: skip
                self.problem = problem
                break
            with self.db.write() as session:
                session.get(VideoOutput, video.id).exported_path = str(target)
                record(session, "file", f"Copied to the output folder: {target}", project_id=project.id, task_id=video.task_id)
            self.bus.publish("videos", project_id=project.id)
        self.problem = problem

    def _copy(self, source: Path, folder: Path, name: str) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        temporary = folder / f".{name}.{os.getpid()}.part"
        try:
            shutil.copyfile(source, temporary)
            target, number = folder / name, 2
            while target.exists():
                target, number = folder / f"{Path(name).stem}_{number}{Path(name).suffix}", number + 1
            temporary.rename(target)
        finally:
            temporary.unlink(missing_ok=True)
        return target
