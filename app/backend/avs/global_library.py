"""The global library: characters, places, sounds and other material that every project may use.

It is a plain folder. The disk is the only record, so nothing here needs the database. Tasks and chats read it. The user
changes it, and the app adds the music and sound effects that a task made. Rules refer to an entry as `global_library/<path>`.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from . import media
from .config import Layout
from .errors import conflict, invalid, not_found
from .models import now
from .paths import existing_file, inside, slugify

NAME = "global_library"
TRASH = ".trash"
LISTED = 300
AUDIO = "audio"
SOUNDS = {"assets/music/": "music", "assets/sfx/": "sfx"}  # project folder -> how names in the library begin
_collecting = threading.Lock()  # two tasks may end at the same time


def locate(layout: Layout, relative: str) -> Path:
    """The path of an entry. Hidden files, such as the trash, are not entries."""
    if any(p.startswith(".") for p in PurePosixPath(relative).parts):
        raise invalid("Names may not start with a dot.", code="unsafe_path")
    return inside(layout.global_library, relative)


def files(root: Path) -> list[Path]:
    """Every file below `root`, by path. Links and hidden files are left out."""
    found = []
    for folder, names, entries in os.walk(root):
        names[:] = [n for n in names if not n.startswith(".") and not Path(folder, n).is_symlink()]
        paths = [Path(folder, n) for n in entries if not n.startswith(".")]
        found += [p for p in paths if p.is_file() and not p.is_symlink()]
    return sorted(found)


def view(layout: Layout, relative: str) -> dict:
    """One folder: its subfolders and files."""
    root, folder = layout.global_library.resolve(), locate(layout, relative)
    if not folder.is_dir():
        raise not_found("The folder")
    folders, items = [], []
    for path in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if path.name.startswith(".") or path.is_symlink():
            continue
        name = str(path.relative_to(root))
        try:
            if path.is_dir():
                inner = files(path)
                folders.append({"name": path.name, "path": name, "files": len(inner), "size": sum(p.stat().st_size for p in inner)})
            elif path.is_file():
                facts, kind = path.stat(), media.kind_of(name)
                items.append(
                    {"path": name, "name": path.name, "kind": kind, "mime": media.mime_of(name), "size": facts.st_size, "text": media.is_text(name),
                     "updated_at": datetime.fromtimestamp(facts.st_mtime, UTC), "version": str(facts.st_mtime_ns),
                     "thumbnail": kind in ("image", "video", "audio")}
                )  # fmt: skip
        except FileNotFoundError:  # it disappeared while we looked
            continue
    return {"path": "" if folder == root else str(folder.relative_to(root)), "folders": folders, "files": items}


def create_folder(layout: Layout, relative: str) -> None:
    target = locate(layout, relative)
    if len(target.name.encode()) > 200:
        raise invalid("That name is too long.")
    if target.exists():
        raise conflict("This name exists already.")
    target.mkdir(parents=True)


def move(layout: Layout, relative: str, folder: str) -> tuple[str, str]:
    """Moves a file or folder into another folder. Nothing is replaced. Returns the old and the new path."""
    root, source, parent = layout.global_library.resolve(), locate(layout, relative), locate(layout, folder)
    if source == root:
        raise invalid("The library itself cannot be moved.")
    if not source.exists():
        raise not_found("The file")
    if not parent.is_dir():
        raise not_found("The folder")
    if parent.is_relative_to(source):
        raise invalid("A folder cannot be moved into itself.")
    target = parent / source.name
    if parent == source.parent:
        raise conflict(f"{source.name} is already in this folder.")
    taken = conflict(f"{source.name} exists already in {parent.name if parent != root else 'the library'}.", "Rename one of them in the file manager.")
    if target.exists():
        raise taken
    if source.is_dir():
        source.rename(target)
    else:
        try:
            os.link(source, target)  # unlike a rename, this never replaces a file
        except FileExistsError:
            raise taken from None
        source.unlink()
    return str(source.relative_to(root)), str(target.relative_to(root))


def trash(layout: Layout, relative: str) -> Path:
    """Moves a file or folder to the trash of the library. Nothing is erased."""
    root, source = layout.global_library.resolve(), locate(layout, relative)
    if source == root:
        raise invalid("The library itself cannot be removed.")
    if not source.exists():
        raise not_found("The file")
    target = root / TRASH / f"{now():%Y%m%d-%H%M%S-%f}" / source.relative_to(root)
    target.parent.mkdir(parents=True)
    source.rename(target)
    return target


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def collect_sounds(layout: Layout, project_name: str, root: Path, paths: list[str]) -> list[str]:
    """Copies the music and sound effects among `paths` of a project into the audio folder. Returns the new entries.

    A sound that the library holds already is left out, and so is one that the user moved to its trash.
    """
    added = []
    library = layout.global_library.resolve()
    with _collecting:
        sizes: dict[int, list[Path]] = {}
        for path in library.rglob("*"):
            if path.is_file() and not path.is_symlink() and media.kind_of(path.name) == "audio":
                sizes.setdefault(path.stat().st_size, []).append(path)
        for relative in sorted(paths):
            start = next((s for s in SOUNDS if relative.startswith(s)), None)
            if start is None or media.kind_of(relative) != "audio":
                continue
            source = existing_file(root, relative)
            if media.probe(source) is None:  # not finished, or not a sound
                continue
            same_size = sizes.setdefault(source.stat().st_size, [])
            if same_size and _digest(source) in map(_digest, same_size):
                continue
            inner = PurePosixPath(relative.removeprefix(start))
            stem = f"{SOUNDS[start]}_{slugify(project_name)}_{'_'.join(inner.with_suffix('').parts)}".encode()[:180].decode(errors="ignore")
            folder = locate(layout, AUDIO)
            folder.mkdir(exist_ok=True)
            temporary = folder / f".collect-{os.urandom(6).hex()}"
            try:
                shutil.copyfile(source, temporary)
                target, number = folder / f"{stem}{inner.suffix.lower()}", 2
                while True:
                    try:
                        os.link(temporary, target)  # unlike a rename, this never replaces a file
                        break
                    except FileExistsError:
                        target, number = folder / f"{stem}_{number}{inner.suffix.lower()}", number + 1
            finally:
                temporary.unlink(missing_ok=True)
            same_size.append(target)
            added.append(str(target.relative_to(library)))
    return added


def guide(layout: Layout) -> str:
    """What Claude is told in every task and chat."""
    root = layout.global_library.resolve()
    found = files(root)
    text = (
        "The user shares characters, places, sounds and other material between all projects in the global library. It is the folder\n"
        f"`{root}`, and you can only read it. A rule or request that names `{NAME}/…` means that path inside this folder."
    )
    if not found:
        return f"{text} It is empty now."
    lines = [f"- `{NAME}/{p.relative_to(root)}`" for p in found[:LISTED]]
    if len(found) > LISTED:
        lines.append(f"- and {len(found) - LISTED} more; list the folder to see them")
    return f"{text}\nIt holds:\n" + "\n".join(lines)
