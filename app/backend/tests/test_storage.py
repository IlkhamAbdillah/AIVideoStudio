"""Cleaning up, and moving a project to another drive and back."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from conftest import make_video

from avs.config import Layout


@pytest.fixture
def drive():
    """A real second file system: the Windows drive in live runs, otherwise memory."""
    base = os.environ.get("AVS_TEST_DRIVE", "/dev/shm")
    folder = Path(tempfile.mkdtemp(prefix="avs-drive-", dir=base))
    yield folder
    for path in folder.rglob("*"):
        if path.is_file():
            path.chmod(0o644)
    shutil.rmtree(folder)


def filled(app) -> tuple[dict, Path]:
    project = app.project()
    root = app.folder(project)
    make_video(root / "long_form/final_video/a_v001.mp4")
    make_video(root / "long_form/renders/d_v001.mp4")
    for number in range(30):
        (root / f"work/blender/s1/f_{number:04d}.png").parent.mkdir(parents=True, exist_ok=True)
        (root / f"work/blender/s1/f_{number:04d}.png").write_bytes(os.urandom(500))
    (root / "work/remotion/node_modules/x").mkdir(parents=True)
    (root / "work/remotion/node_modules/x/run.sh").write_text("#!/bin/sh")
    (root / "work/remotion/node_modules/x/run.sh").chmod(0o755)
    (root / "work/remotion/node_modules/link").symlink_to("x/run.sh")
    (root / "work/remotion/index.ts").write_text("source")
    (root / "assets/images/keep.png").write_bytes(b"picture")
    script = root / "scripts/s.md"
    script.write_text("one")
    app.studio.library.sync_project(project["id"], final=True)
    script.write_text("two, longer")
    app.studio.library.sync_project(project["id"], final=True)
    return project, root


def groups(app, project) -> dict:
    return {g["key"]: g for g in app.get(f"/projects/{project['id']}/storage")["cleanable"]}


def test_temporary_files_are_not_part_of_the_project_size(app):
    project = app.project()
    app.run(project, "[[bash head -c 3000000 /dev/zero > $TMPDIR/big.bin]] [[bash head -c 1000000 /dev/zero > work/part.bin]]")
    found = app.get(f"/projects/{project['id']}/storage")
    real = sum({p.stat().st_ino: p.stat().st_size for p in app.folder(project).rglob("*") if p.is_file()}.values())
    assert found["size"] == real and 1_000_000 < real < 3_000_000  # with the kept version
    assert found["temporary"] >= 3_000_000 and next(g for g in found["cleanable"] if g["key"] == "temporary")["size"] == found["temporary"]


def test_clean_up_deletes_only_what_was_shown(app):
    project, root = filled(app)
    found = groups(app, project)
    assert set(found) == {"drafts", "frames", "caches", "versions"}
    assert found["frames"]["files"] == 30 and found["frames"]["size"] == 15000
    assert found["caches"]["folders"][0]["path"] == "work/remotion/node_modules"
    url = f"/projects/{project['id']}/cleanup"

    (root / "work/blender/s1/new.png").write_bytes(b"new")
    app.call("POST", url, 409, json={"items": {"frames": found["frames"]["digest"]}})
    assert len(list((root / "work/blender/s1").iterdir())) == 31, "nothing is deleted when the list has changed"
    app.call("POST", url, 422, json={"items": {"finals": "x"}})

    done = app.post(url, {"items": {k: g["digest"] for k, g in groups(app, project).items()}})
    assert done["failed"] == 0
    assert not (root / "work/blender/s1").exists() and not (root / "work/remotion/node_modules").exists()
    assert (root / "work/remotion/index.ts").exists() and (root / "assets/images/keep.png").exists()
    assert (root / "long_form/renders").is_dir() and not list((root / "long_form/renders").iterdir())
    videos = {v["kind"]: v for v in app.get(f"/projects/{project['id']}/videos")["videos"]}
    assert videos["final"]["available"] and not videos["render"]["available"]
    script = next(a for a in app.get(f"/assets?project_id={project['id']}&q=s.md")["assets"] if a["path"] == "scripts/s.md")
    assert [v["available"] for v in app.get(f"/assets/{script['id']}")["versions"]] == [True, False]


def test_move_away_and_back(app, drive):
    app.call("PUT", "/settings", json={"values": {"output_dir": str(drive)}})
    project, root = filled(app)
    number = project["id"]
    app.until(lambda: any(v["exported"] for v in app.get(f"/projects/{number}/videos")["videos"]))
    videos = app.get(f"/projects/{number}/videos")["videos"]
    assets = {a["path"]: a["version"] for a in app.get(f"/assets?project_id={number}&limit=500")["assets"]}
    tree = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def moved(to):
        app.call("POST", f"/projects/{number}/move", 202, json={"to": to})
        job = app.until(lambda: (j := next(p for p in app.get("/storage")["projects"] if p["id"] == number)["move"]) and not j["active"] and j, timeout=60)
        assert not job["error"], job

    moved("storage")
    away = drive / "Project files" / root.name
    assert app.folder(app.get(f"/projects/{number}")) == away and not root.exists()
    assert {str(p.relative_to(away)): p.read_bytes() for p in away.rglob("*") if p.is_file()} == tree | {
        ".versions/moved.json": (away / ".versions/moved.json").read_bytes()
    }
    assert app.http.get(f"/api/videos/{videos[0]['id']}/stream").status_code == 200
    refused = app.task(project, "work", status=409)
    assert refused["error"]["code"] == "project_stored"
    app.call("PUT", f"/projects/{number}/files?folder=references&name=a.txt", 409, content=b"x")
    app.post("/reconcile")
    (away / "scripts/s.md").write_text("changed on the drive")
    os.utime(away / "scripts/s.md", (1_600_000_000, 1_600_000_000))

    moved("workspace")
    assert not away.exists() and app.folder(app.get(f"/projects/{number}")) == root
    tree["scripts/s.md"] = b"changed on the drive"
    now = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert {k: v for k, v in now.items() if k in tree} == tree
    assert os.access(root / "work/remotion/node_modules/x/run.sh", os.X_OK) and (root / "work/remotion/node_modules/link").is_symlink()
    assert (root / "long_form/final_video/a_v001.mp4").stat().st_mode & 0o222 == 0
    after = {a["path"]: a["version"] for a in app.get(f"/assets?project_id={number}&limit=500")["assets"]}
    assert after == assets | {"scripts/s.md": assets["scripts/s.md"] + 1}, "only the changed file has a new version"
    assert [(v["id"], v["version"]) for v in app.get(f"/projects/{number}/videos")["videos"]] == [(v["id"], v["version"]) for v in videos]
    assert not list((app.studio.layout.task_data / "moves").iterdir())
    assert app.run(project, "[[write scripts/new.md|x]]")["status"] == "completed"


def test_move_is_refused_or_undone(app, drive, monkeypatch):
    project, root = filled(app)
    url = f"/projects/{project['id']}/move"
    app.call("POST", url, 422, json={"to": "storage"})  # the default output folder is on the same disk
    app.call("PUT", "/settings", json={"values": {"output_dir": str(drive)}})
    task = app.task(project, "[[sleep 30]]")
    app.call("POST", url, 409, json={"to": "storage"})
    app.post(f"/tasks/{task['id']}/cancel")
    app.wait(task)
    app.until(lambda: not app.studio.runner.running)
    (root / "work/A.txt").write_text("1")
    (root / "work/a.txt").write_text("2")

    def attempt() -> str:
        app.call("POST", url, 202, json={"to": "storage"})
        return app.until(lambda: (j := app.studio.storage.jobs[project["id"]]) and not j["active"] and j["error"])

    assert "apart" in attempt()
    (root / "work/a.txt").unlink()
    monkeypatch.setattr("avs.storage._digest", lambda path: "wrong")
    assert "not identical" in attempt()
    assert root.is_dir() and not list(drive.glob("Project files/.*")) and not list(drive.glob("Project files/*"))
    assert app.run(project, "[[write scripts/new.md|x]]")["status"] == "completed", "the project can be used again"


@pytest.mark.parametrize("committed", [False, True])
def test_crash_during_the_last_step(app, drive, committed):
    """The program ends after both folders were renamed, before or after the database knows."""
    project, root = filled(app)
    app.stop()
    dest = drive / "Project files" / root.name
    shutil.copytree(root, dest, symlinks=True)
    root.rename(root.with_name(f".moved-{root.name}"))
    journals = Layout(app.root).task_data / "moves"
    journals.mkdir()
    (journals / f"{project['id']}.json").write_text(json.dumps({"source": str(root), "dest": str(dest)}))
    if committed:
        import sqlite3

        with sqlite3.connect(app.root / "database/studio.db") as connection:
            connection.execute("UPDATE projects SET location = ? WHERE id = ?", (str(dest), project["id"]))
        connection.close()
    app.start()
    assert app.folder(app.get(f"/projects/{project['id']}")) == (dest if committed else root)
    assert dest.is_dir() == committed and root.is_dir() != committed
    assert not root.with_name(f".moved-{root.name}").exists() and not list(journals.iterdir())
