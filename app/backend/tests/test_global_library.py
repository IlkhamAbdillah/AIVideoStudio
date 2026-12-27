"""Material that all projects share: the user changes it, Claude only reads it."""

from __future__ import annotations

from pathlib import Path


def upload(app, folder: str, name: str, content: bytes, status=201):
    return app.call("PUT", "/library/files", status, params={"folder": folder, "name": name}, content=content)


def test_files_are_added_shown_and_moved_to_the_trash(app):
    assert [f["name"] for f in app.get("/library")["folders"]] == ["audio", "characters", "environments", "styles"]
    app.post("/library/folders", {"path": "characters/budi"}, 201)
    app.post("/library/folders", {"path": "characters/budi"}, 409)
    assert upload(app, "characters/budi", "about.md", b"Red cap")["path"] == "characters/budi/about.md"
    assert upload(app, "characters/budi", "about.md", b"Other")["path"] == "characters/budi/about_2.md", "nothing is replaced"
    files = app.get("/library", params={"path": "characters/budi"})["files"]
    assert [f["name"] for f in files] == ["about.md", "about_2.md"]
    assert app.get("/library/text", params={"path": "characters/budi/about.md"})["text"] == "Red cap"
    assert app.http.get("/api/library/content", params={"path": "characters/budi/about.md"}).content == b"Red cap"
    moved = app.call("DELETE", "/library/entries", params={"path": "characters/budi"})["moved_to"]
    assert Path(moved, "about.md").read_text() == "Red cap"
    assert all(f["files"] == 0 for f in app.get("/library")["folders"])


def test_paths_stay_inside(app):
    (app.root / "global_library/link").symlink_to(app.root / "config")
    for path in ("../config/access_key", "/etc/passwd", ".trash", "characters/../../config", "link/access_key"):
        app.get("/library/text", 422, params={"path": path})
        app.call("DELETE", "/library/entries", 422, params={"path": path})
        upload(app, path, "x.md", b"x", 422)
    app.call("DELETE", "/library/entries", 422, params={"path": ""})
    assert "link" not in [f["name"] for f in app.get("/library")["folders"]]


def test_tasks_and_chats_read_it_but_cannot_change_it(app):
    folder = app.root / "global_library/characters/budi"
    folder.mkdir()
    (folder / "about.md").write_text("Budi wears a red cap")
    project = app.project()
    task = app.run(project, f"[[read {folder}/about.md]] [[bash cp {folder}/about.md assets/budi.md]] [[write {folder}/new.md|x]]"
                            f"[[bash echo x > {folder}/about.md; touch {folder}/b.md]]")  # fmt: skip
    assert "Budi wears a red cap" in app.log(task) and (app.folder(project) / "assets/budi.md").read_text() == "Budi wears a red cap"
    assert [p.name for p in folder.iterdir()] == ["about.md"] and (folder / "about.md").read_text() == "Budi wears a red cap"
    system = (app.root / f"task_data/task-{task['id']:06d}/attempt-1/control/system_prompt.md").read_text()
    assert "- `global_library/characters/budi/about.md`" in system and str(app.root / "global_library") in system
    for body in ({"project_id": project["id"]}, {}):
        text = f"[[system global_library/characters/budi/about.md]] [[read {folder}/about.md]]"
        chat = app.post("/chats", body | {"message": text}, 201)
        done = app.until(lambda c=chat: not (v := app.get(f"/chats/{c['id']}"))["answering"] and v)
        assert done["messages"][-1]["text"] == "known"


def tone(path: str, pitch: int) -> str:
    return f"[[bash ffmpeg -v error -f lavfi -i sine=frequency={pitch}:duration=1 {path}]]"


def sounds(app) -> list[str]:
    return sorted(p.name for p in (app.root / "global_library/audio").iterdir())


def test_music_and_effects_of_a_task_are_shared_once(app):
    project = app.project("Deep sea")
    made = tone("assets/music/calm.wav", 300) + "[[bash mkdir assets/sfx/ui]]" + tone("assets/sfx/ui/pop.wav", 500)
    task = app.run(project, made + tone("assets/audio/narration.wav", 700) + "[[write assets/sfx/broken.wav|not a sound]]")
    assert task["status"] == "completed"
    assert sounds(app) == ["music_deep-sea_calm.wav", "sfx_deep-sea_ui_pop.wav"]
    assert "Added to the global library: audio/music_deep-sea_calm.wav" in app.log(task)
    system = (app.root / f"task_data/task-{task['id']:06d}/attempt-1/control/system_prompt.md").read_text()
    assert "Music and sound effects are reused between projects" in system

    # Used again elsewhere: no second copy. The same name with another sound: both stay.
    shared = app.root / "global_library/audio/music_deep-sea_calm.wav"
    before = shared.read_bytes()
    app.run(app.project("Other"), f"[[bash cp {shared} assets/music/again.wav]]")
    app.run(app.project("Deep sea"), tone("assets/music/calm.wav", 900))
    assert sounds(app) == ["music_deep-sea_calm.wav", "music_deep-sea_calm_2.wav", "sfx_deep-sea_ui_pop.wav"]
    assert shared.read_bytes() == before

    # What the user removed stays removed.
    app.call("DELETE", "/library/entries", params={"path": "audio/sfx_deep-sea_ui_pop.wav"})
    app.run(project, "[[bash cp assets/sfx/ui/pop.wav assets/sfx/pop_2.wav]]")
    assert "sfx" not in "".join(sounds(app))


def test_sounds_of_a_failed_attempt_are_shared_after_the_task_is_continued(app):
    project = app.project("Deep sea")
    task = app.run(project, "[[once bash ffmpeg -v error -f lavfi -i sine=duration=1 assets/sfx/pop.wav]] [[once exit 3]]")
    assert task["status"] == "failed" and sounds(app) == []
    app.post(f"/tasks/{task['id']}/retry", {"mode": "resume"})
    assert app.wait(task)["status"] == "completed" and sounds(app) == ["sfx_deep-sea_pop.wav"]


def test_entries_move_between_folders_without_replacing(app):
    for name in ("characters/budi", "characters/old"):
        app.post("/library/folders", {"path": name}, 201)
    upload(app, "characters", "cap.md", b"red")
    rule = "The presenter wears `global_library/characters/cap.md`."
    app.post("/rules/global/add", {"name": "GLOBAL_RULES.md", "text": rule})
    moved = app.post("/library/move", {"path": "characters/cap.md", "folder": "characters/budi"})
    assert moved == {"path": "characters/budi/cap.md", "named_in": ["GLOBAL_RULES.md (global)"]}
    upload(app, "characters", "cap.md", b"blue")
    app.post("/library/move", {"path": "characters/cap.md", "folder": "characters/budi"}, 409)
    assert (app.root / "global_library/characters/budi/cap.md").read_bytes() == b"red"
    assert (app.root / "global_library/characters/cap.md").read_bytes() == b"blue"
    assert app.post("/library/move", {"path": "characters/budi", "folder": "styles"})["path"] == "styles/budi"
    assert app.post("/library/move", {"path": "styles/budi/cap.md", "folder": ""})["path"] == "cap.md"
    for path, folder, status in (("styles", "styles/budi", 422), ("cap.md", "../config", 422), ("cap.md", "", 409), ("cap.md", "none", 404),
                                 ("none.md", "styles", 404), ("../config/access_key", "styles", 422)):  # fmt: skip
        app.post("/library/move", {"path": path, "folder": folder}, status)
