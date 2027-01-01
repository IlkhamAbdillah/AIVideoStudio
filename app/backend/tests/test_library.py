"""Projects, rules, files, previews and settings."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest
from conftest import make_video

from avs.paths import linux_path


def asset(app, project, path):
    found = app.get("/assets", params={"project_id": project["id"], "q": path})["assets"]
    return next((a for a in found if a["path"] == path), None)


def test_project_life_cycle(app):
    project = app.project("Volcánoes & Lava!", kinds=("long",))
    folder = app.folder(project)
    assert folder.name == "project-001-volcanoes-lava"
    for name in ("references/characters", "assets/sfx", "long_form/final_video", "shorts/final_video", "revisions", "logs"):
        assert (folder / name).is_dir()
    changed = app.call("PATCH", f"/projects/{project['id']}", json={"name": "Lava", "formats": [
        {"kind": "short", "width": 720, "height": 1280, "fps": 60, "target_seconds": 45}]})  # fmt: skip
    assert changed["name"] == "Lava" and [f["kind"] for f in changed["formats"]] == ["long", "short"]
    assert app.folder(changed) == folder  # renaming never moves files
    assert "720x1280, 60 fps, about 45 seconds" in (folder / "PROJECT_INFO.md").read_text()
    app.call("PATCH", f"/projects/{project['id']}", json={"archived": True})
    assert not app.get("/projects")["projects"] and len(app.get("/projects", params={"archived": True})["projects"]) == 1
    app.task(project, "hello there", "long", 409)
    app.call("DELETE", f"/projects/{project['id']}", 422)
    moved = app.call("DELETE", f"/projects/{project['id']}", params={"confirm": "Lava"})["moved_to"]
    assert Path(moved, "PROJECT_RULES.md").is_file() and not folder.exists()
    app.get(f"/projects/{project['id']}", 404)
    assert app.project("Next")["id"] == 2


def test_invalid_projects_and_tasks(app):
    app.post("/projects", {"name": "x", "formats": []}, 422)
    app.post("/projects", {"name": "x", "formats": [{"kind": "long", "width": 1921, "height": 1080, "fps": 30}]}, 422)
    project = app.project(kinds=("long",))
    assert "does not use that format" in app.task(project, "hello there", "short", 422)["error"]["message"]
    app.task(project, "hello there", "long", 422, affected_files=["../../x"])
    app.call("PATCH", f"/projects/{project['id']}", 422, json={"formats": [{"kind": "long", "enabled": False, "width": 128, "height": 128, "fps": 1}]})
    app.get("/nonsense", 404)


def test_rules_keep_every_version(app):
    rule = next(r for r in app.get("/rules/global")["rules"] if r["name"] == "GLOBAL_RULES.md")
    assert rule["status"] == "template" and rule["version"] == 1
    save = {"name": rule["name"], "content": "New rule", "base_version": 1, "note": "why"}
    rule = app.call("PUT", "/rules/global", json=save)["rules"][0]
    assert rule["version"] == 2 and rule["status"] == "ready" and rule["versions"][0]["note"] == "why"
    assert app.call("PUT", "/rules/global", 409, json=save)["error"]["code"] == "rule_changed"
    assert "Global rules" in app.http.get("/api/rules/global/GLOBAL_RULES.md/versions/1").text
    # Edited in another program, then deleted.
    path = app.root / "global_rules/GLOBAL_RULES.md"
    path.write_text("From an editor")
    app.until(lambda: app.get("/rules/global")["rules"][0]["version"] == 3, 6, f"the edit; {app.studio.watcher.state}")
    path.unlink()
    app.until(path.exists, what="the restored rule file")
    assert path.read_text() == "From an editor"
    app.call("PUT", "/rules/global", 404, json={"name": "../x.md", "content": ""})


def test_file_changes_are_noticed_and_old_versions_kept(app):
    project = app.project()
    path = app.folder(project) / "scripts/a.md"
    path.write_text("one")
    app.until(lambda: asset(app, project, "scripts/a.md"), what="the new file")
    path.write_text("two!")
    changed = app.until(lambda: (a := asset(app, project, "scripts/a.md")) and a["version"] == 2 and a, what="the changed file")
    os.utime(path)  # touched, but not changed
    app.post("/reconcile")
    assert asset(app, project, "scripts/a.md")["version"] == 2
    assert app.get(f"/assets/{changed['id']}/text", params={"version": 1})["text"] == "one"
    path.unlink()
    app.until(lambda: not asset(app, project, "scripts/a.md"), what="the deletion")
    detail = app.get(f"/assets/{changed['id']}")
    assert detail["missing"] and [v["available"] for v in detail["versions"]] == [True, True]
    messages = [i["message"] for i in app.get("/activity", params={"category": "file"})["items"]]
    assert {"New: scripts/a.md", "Changed: scripts/a.md", "Deleted: scripts/a.md"} <= set(messages)


def test_large_files_are_linked_not_copied(app):
    app.call("PUT", "/settings", json={"values": {"version_copy_limit_mb": 0}})
    project = app.project()
    path = app.folder(project) / "assets/music/song.bin"
    path.write_bytes(b"a" * 5000)
    app.post("/reconcile")
    time.sleep(1.1)
    app.post("/reconcile")
    entry = asset(app, project, "assets/music/song.bin")
    assert path.stat().st_nlink == 2
    path.unlink()
    path.write_bytes(b"b" * 5000)
    app.studio.library.sync_project(project["id"], final=True)
    assert app.http.get(f"/api/assets/{entry['id']}/content", params={"version": 1}).content == b"a" * 5000


def test_unfinished_video_is_not_registered(app):
    """FFmpeg is still writing: nothing appears until the file is complete."""
    project = app.project()
    target = app.folder(project) / "long_form/final_video/slow.mp4"
    process = subprocess.Popen(["ffmpeg", "-v", "error", "-re", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=4", "-pix_fmt", "yuv420p", target])
    app.until(target.exists)
    time.sleep(2)
    assert not app.get(f"/projects/{project['id']}/videos")["videos"]
    process.wait()
    video = app.until(lambda: app.get(f"/projects/{project['id']}/videos")["videos"], what="the finished video")[0]
    assert video["media"]["duration"] == pytest.approx(4, abs=0.1) and target.stat().st_mode & 0o222 == 0


def test_video_streaming_supports_ranges(app):
    project = app.project()
    path = make_video(app.folder(project) / "long_form/final_video/a.mp4")
    app.studio.library.sync_project(project["id"], final=True)
    video = app.get(f"/projects/{project['id']}/videos")["videos"][0]
    assert (video["media"]["width"], video["media"]["height"], video["media"]["aspect"]) == (320, 180, "16:9")
    url, data = f"/api/videos/{video['id']}/stream", path.read_bytes()
    whole = app.http.get(url)
    assert whole.content == data and whole.headers["accept-ranges"] == "bytes" and whole.headers["content-type"] == "video/mp4"
    part = app.http.get(url, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == data[100:200] and part.headers["content-range"] == f"bytes 100-199/{len(data)}"
    assert app.http.get(url, headers={"Range": "bytes=-50"}).content == data[-50:]
    assert app.http.get(url, headers={"Range": f"bytes={len(data)}-"}).status_code == 416
    assert app.http.get(f"/api/videos/{video['id']}/thumbnail").content[:2] == b"\xff\xd8"


def test_uploads_never_replace(app):
    project = app.project()
    url = f"/api/projects/{project['id']}/files"
    where = {"folder": "references/characters", "name": "hero.png"}
    names = [app.http.put(url, params=where, content=b"png").json()["path"] for _ in range(2)]
    assert names == ["references/characters/hero.png", "references/characters/hero_2.png"]
    for bad in ({"folder": "logs"}, {"folder": "references/../.."}, {"name": "../x"}, {"name": ".hidden"}):
        assert app.http.put(url, params={**where, **bad}, content=b"x").status_code == 422, bad
    assert app.http.put(url, params=where, content=b"").status_code == 422
    assert not list((app.folder(project) / "references/characters").glob(".upload*"))


def test_project_thumbnail(app, tmp_path):
    project, other = app.project(), app.project("Other")
    picture = tmp_path / "cover.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:size=64x36", "-frames:v", "1", str(picture)], check=True)
    url = f"/projects/{project['id']}"

    def add(name: str, content: bytes) -> int:
        return app.call("PUT", f"{url}/files", 201, params={"folder": "assets/thumbnails", "name": name}, content=content)["asset_id"]

    def choose(asset: int | None, status=200, target=url) -> dict:
        return app.call("PATCH", target, status, json={"thumbnail_asset_id": asset})

    assert project["thumbnail"] is None
    good, text, broken = add("cover.png", picture.read_bytes()), add("a.txt", b"x"), add("bad.png", b"no picture")
    assert choose(good)["thumbnail"]["path"] == "assets/thumbnails/cover.png"
    choose(text, 422)
    choose(broken, 422)
    choose(good, 404, f"/projects/{other['id']}")
    assert app.call("PATCH", url, json={"description": "x"})["thumbnail"]["id"] == good, "other changes keep it"
    assert choose(None)["thumbnail"] is None and (app.folder(project) / "assets/thumbnails/cover.png").exists()
    choose(good)
    (app.folder(project) / "assets/thumbnails/cover.png").unlink()
    app.until(lambda: app.get(url)["thumbnail"] is None)


def test_library_filters_and_previews(app):
    project = app.project()
    folder = app.folder(project)
    make_video(folder / "long_form/renders/clip.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-i", folder / "long_form/renders/clip.mp4", folder / "assets/audio/a.wav"], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-i", folder / "long_form/renders/clip.mp4", "-frames:v", "1", folder / "assets/images/a.png"], check=True)
    app.studio.library.sync_project(project["id"], final=True)
    for kind, start in (("image", b"\xff\xd8"), ("video", b"\xff\xd8"), ("audio", b"\x89PNG")):
        found = app.get("/assets", params={"kind": kind})["assets"]
        assert len(found) == 1 and app.http.get(f"/api/assets/{found[0]['id']}/preview").content.startswith(start)
    assert app.get("/assets", params={"folder": "assets", "sort": "name"})["total"] == 2
    root = app.get(f"/projects/{project['id']}/assets")
    assert "long_form" in [f["name"] for f in root["folders"]] and "logs" not in [f["name"] for f in root["folders"]]
    assert app.get("/assets", params={"q": "100%"})["total"] == 0


def test_scenes_file(app):
    project = app.project()
    scenes = app.folder(project) / "scripts/scenes.json"
    scenes.write_text('{"scenes": [{"id": "scene_001"}]}')
    assert app.get(f"/projects/{project['id']}/scripts")["scenes"] == [{"id": "scene_001"}]
    scenes.write_text("{broken")
    assert "cannot be read" in app.get(f"/projects/{project['id']}/scripts")["problem"]


def test_settings_diagnostics_and_backup(app):
    app.call("PUT", "/settings", 422, json={"values": {"max_concurrent_tasks": 0}})
    app.call("PUT", "/settings", 422, json={"values": {"nonsense": 1}})
    assert app.call("PUT", "/settings", json={"values": {"model": "opus"}})["values"]["model"] == "opus"
    result = {c["id"]: c["status"] for c in app.get("/diagnostics")["checks"]}
    assert result["claude"] == result["sandbox"] == result["ffmpeg"] == result["database"] == result["storage"] == "ok"
    assert result["voice_studio"] == "warn"
    assert Path(app.post("/backups", status=201)["path"]).stat().st_size > 10000
    app.stop()
    app.start()
    assert app.get("/settings")["values"]["model"] == "opus"
    assert "/api/projects/{project_id}/tasks" in app.http.get("/api/openapi.json").json()["paths"]


def test_watching_survives_many_changes_and_errors(app, monkeypatch):
    """The sync thread once died when a change arrived while it was reading the list of changes."""
    project = app.project()
    folder = app.folder(project)
    original, failures = app.studio.library.sync_project, []

    def flaky(project_id, **options):
        if len(failures) < 2:
            failures.append(1)
            raise RuntimeError("temporary problem")
        return original(project_id, **options)

    monkeypatch.setattr(app.studio.library, "sync_project", flaky)
    for number in range(40):
        (folder / f"work/file-{number}.txt").write_text(str(number))
        time.sleep(0.02)
    app.until(lambda: app.get(f"/assets?project_id={project['id']}&folder=work")["total"] == 40, what="all files")
    assert failures


def test_finished_videos_are_copied_to_the_output_folder(app, tmp_path):
    chosen = tmp_path / "My output"
    app.call("PUT", "/settings", json={"values": {"output_dir": str(chosen)}})
    project = app.project()
    video = "long_form/final_video/a_v001.mp4"
    make_video(app.folder(project) / video)
    make_video(app.folder(project) / "long_form/renders/draft.mp4")

    def copied():
        return next((v for v in app.get(f"/projects/{project['id']}/videos")["videos"] if v["exported"]), None)

    copy = Path(app.until(copied)["exported"]["path"])
    assert copy == chosen / Path(project["folder"]["path"]).name / "Long-form" / "a_v001.mp4"
    assert copy.read_bytes() == (app.folder(project) / video).read_bytes()
    assert [p for p in chosen.rglob("*") if p.is_file()] == [copy], "drafts and temporary files stay out"
    copy.write_bytes(b"mine")
    make_video(app.folder(project) / "shorts/final_video/a_v001.mp4", "180x320")
    app.until(lambda: (chosen / copy.parts[-3] / "Short-form/a_v001.mp4").is_file())
    assert copy.read_bytes() == b"mine", "copies are never replaced"


def test_output_folder_problems(app, tmp_path):
    for bad in ("relative/path", "/", "C:\\", str(app.studio.layout.projects / "x"), str(app.root), "/proc/nothing"):
        app.call("PUT", "/settings", 422, json={"values": {"output_dir": bad}})
    chosen = tmp_path / "away"
    app.call("PUT", "/settings", json={"values": {"output_dir": str(chosen)}})
    chosen.rmdir()
    chosen.write_text("in the way")
    project = app.project()
    make_video(app.folder(project) / "long_form/final_video/a_v001.mp4")
    app.until(lambda: app.get("/settings")["output"]["problem"])
    chosen.unlink()
    app.studio.exporter.wake()
    app.until(lambda: list(chosen.rglob("a_v001.mp4")))
    app.until(lambda: not app.get("/settings")["output"]["problem"])


def test_windows_paths():
    assert linux_path(r"C:\Users\me\My Videos") == "/mnt/c/Users/me/My Videos"
    assert linux_path('"d:/x/"') == "/mnt/d/x"
    assert linux_path(r"\\wsl.localhost\Ubuntu\home\me") == "/home/me"
    assert linux_path("/home/me") == "/home/me"
