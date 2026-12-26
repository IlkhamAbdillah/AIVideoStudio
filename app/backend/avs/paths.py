"""Workspace layout and path safety. Every path that comes from outside goes through `inside`."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path, PurePosixPath

from .errors import invalid, not_found

FORMAT_DIRS = {"long": "long_form", "short": "shorts"}
# The Claude process may write here. Everything else in a project is read-only for it.
SHARED_DIRS = ("scripts", "assets", "work")
WORKSPACE = (
    "references/characters",
    "references/environments",
    "references/visual_style",
    "scripts",
    "assets/images",
    "assets/audio",
    "assets/music",
    "assets/sfx",
    "assets/animations",
    *(f"{d}/{s}" for d in FORMAT_DIRS.values() for s in ("scenes", "renders", "final_video")),
    "work",
    "revisions",
    "logs",
    ".versions",
)
# Written by the app itself; shown elsewhere, so not listed as assets.
APP_FILES = {"logs", "revisions", "production_state.json"}
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "cache", "tmp", "frames"}


def project_root(layout, project) -> Path:
    """The folder of a project: in the workspace, or where it was moved to."""
    return Path(project.location) if project.location else layout.projects / project.dir_name


def slugify(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:40].strip("-") or "video"


def inside(root: Path, relative: str) -> Path:
    """Join, refusing absolute paths, '..', control characters and symlinks that lead out of `root`."""
    if "\\" in relative or any(ord(c) < 32 for c in relative):
        raise invalid("That file name contains characters that are not allowed.", code="unsafe_path")
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts:
        raise invalid("The path must stay inside the project folder.", code="unsafe_path")
    base = root.resolve()
    target = (base / pure).resolve()
    if target != base and base not in target.parents:
        raise invalid("The path must stay inside the project folder.", code="unsafe_path")
    return target


def existing_file(root: Path, relative: str) -> Path:
    path = inside(root, relative)
    if not path.is_file():
        raise not_found("The file")
    return path


def skipped(relative: str) -> bool:
    """Hidden folders, dependencies and scratch output are not listed as assets."""
    parts = PurePosixPath(relative).parts
    return parts[0] in APP_FILES or any(p.startswith(".") for p in parts) or any(p in SKIP_DIRS for p in parts[:-1])


def scan(root: Path) -> dict[str, tuple[int, int, int]]:
    """Relative path -> (size, mtime_ns, inode) for every listed file. Symlinks are ignored."""
    found: dict[str, tuple[int, int, int]] = {}
    stack = [(root, "")]
    while stack:
        folder, prefix = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            relative = prefix + entry.name
            try:
                if entry.is_symlink() or entry.name.startswith(".") or (not prefix and entry.name in APP_FILES):
                    continue
                if entry.is_dir():
                    if entry.name not in SKIP_DIRS:
                        stack.append((Path(entry.path), relative + "/"))
                elif entry.is_file():
                    info = entry.stat(follow_symlinks=False)
                    found[relative] = (info.st_size, info.st_mtime_ns, info.st_ino)
            except OSError:  # it disappeared while we looked
                continue
    return found


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(content, encoding="utf-8")
    os.replace(temporary, path)


def on_wsl() -> bool:
    return "microsoft" in os.uname().release.lower()


def display_path(path: Path) -> dict[str, str | None]:
    """The path to show, plus its Windows form under WSL."""
    windows = None
    if on_wsl():
        distro = os.environ.get("WSL_DISTRO_NAME")
        parts = path.parts
        if len(parts) > 2 and parts[1] == "mnt" and len(parts[2]) == 1:
            windows = f"{parts[2].upper()}:\\" + "\\".join(parts[3:])
        elif distro:
            windows = rf"\\wsl.localhost\{distro}" + str(path).replace("/", "\\")
    return {"path": str(path), "windows_path": windows}


def windows_path(path: Path) -> str:
    shown = display_path(path)["windows_path"]
    if shown is None:
        raise invalid(f"{path} has no Windows path.", "Start the app inside WSL.")
    return shown


def linux_path(raw: str) -> str:
    """Turn a Windows path into the WSL one. Linux paths stay as they are."""
    text = raw.strip().strip('"')
    if drive := re.match(r"^([A-Za-z]):([\\/].*)?$", text):
        return f"/mnt/{drive[1].lower()}" + (drive[2] or "").replace("\\", "/").rstrip("/")
    if share := re.match(r"^\\\\wsl(?:\.localhost|\$)\\[^\\]+(\\.*)?$", text, re.I):
        return (share[1] or "/").replace("\\", "/")
    return str(Path(text).expanduser())


def pick_folder(start: Path) -> str | None:
    """The folder dialog of Windows. Returns None when the user cancels."""
    shell = shutil.which("powershell.exe") if on_wsl() else None
    if shell is None:
        raise invalid("The folder dialog is only available under Windows.", "Type the path instead.", "no_folder_dialog")
    script = (
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Add-Type -AssemblyName System.Windows.Forms; "
        "$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true}; "
        "$dialog = New-Object System.Windows.Forms.FolderBrowserDialog; $dialog.Description = 'Output folder for finished videos'; "
        "$dialog.SelectedPath = [Console]::In.ReadLine(); "
        "if ($dialog.ShowDialog($owner) -eq 'OK') { $dialog.SelectedPath }"
    )
    try:
        done = subprocess.run([shell, "-NoProfile", "-STA", "-Command", script], input=(display_path(start)["windows_path"] or "") + "\n",
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)  # fmt: skip
    except subprocess.TimeoutExpired:
        return None
    if done.returncode != 0:
        raise invalid("The folder dialog could not be opened.", "Type the path instead.", "no_folder_dialog")
    return done.stdout.strip() or None


def open_in_file_manager(path: Path) -> None:
    """Open a folder, or show a file in its folder. The path is one argument, never a shell string."""
    if on_wsl() and (explorer := shutil.which("explorer.exe")):
        target = display_path(path)["windows_path"] or str(path)
        command = [explorer, f"/select,{target}"] if path.is_file() else [explorer, target]
    elif opener := shutil.which("xdg-open") or shutil.which("open"):
        command = [opener, str(path if path.is_dir() else path.parent)]
    else:
        raise invalid("No file manager was found on this computer.", "Copy the path instead.", "no_file_manager")
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
