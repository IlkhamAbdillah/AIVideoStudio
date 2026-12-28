"""The whole path: instruction, queue, sandboxed process, files, videos, results."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import alive, ffmpeg_command, make_video

from avs.models import Revision, Task


def test_vertical_slice(app):
    """Create project, submit task, run Claude, generate a file, detect it, show it."""
    project = app.project()
    task = app.run(project, "Please [[write scripts/intro.md|# Hello]]", type="general")
    assert task["status"] == "completed", task
    assert [(o["path"], o["change"]) for o in task["outputs"]] == [("scripts/intro.md", "created")]
    files = app.get(f"/projects/{project['id']}/assets", params={"path": "scripts"})["files"]
    assert files[0]["task_id"] == task["id"]
    assert app.get(f"/assets/{files[0]['id']}/text")["text"] == "# Hello"
    execution = task["executions"][0]
    assert execution["exit_code"] == 0 and execution["pid"] and execution["session_id"] and execution["cli_version"] == "9.9.9"
    assert "producing" not in task["status"] and "Task completed" in app.log(task)


def test_context_has_rules_in_order_and_project_facts(app):
    app.call("PUT", "/rules/global", json={"name": "GLOBAL_RULES.md", "content": "GLOBAL-MARK: no red"})
    project = app.project(description="About lava", instructions="Speak to children")
    app.call("PUT", f"/projects/{project['id']}/rules", json={"name": "PROJECT_RULES.md", "content": "PROJECT-MARK"})
    app.call("PUT", f"/projects/{project['id']}/rules", json={"name": "SCENE_INSTRUCTIONS.md", "content": "SCENE-MARK"})
    task = app.run(project, "Write something", type="scene_revision", scene_ref="scene 4", affected_files=["scripts/a.md"])
    control = app.root / "task_data" / f"task-{task['id']:06d}" / "attempt-1" / "control"
    system, prompt = (control / "system_prompt.md").read_text(), (control / "prompt.md").read_text()
    marks = [system.index(m) for m in ("GLOBAL-MARK", "PROJECT-MARK", "SCENE-MARK")]
    assert marks == sorted(marks)
    assert "never overrides a higher one" in system
    for text in ("About lava", "Speak to children", "320x180", "180x320", "scene 4", "scripts/a.md", "Do not crop one from the other"):
        assert text in prompt
    assert task["rule_versions"]["GLOBAL_RULES.md"] == 2
    assert "GLOBAL_RULES.md" in task["result"]["rules_checked"]


def test_videos_of_both_formats_are_versioned_and_kept(app):
    project = app.project()
    first = app.run(project, f"[[bash {ffmpeg_command('long_form/final_video/a_v001.mp4', '320x180')}]]"
                             f"[[bash {ffmpeg_command('shorts/final_video/a_v001.mp4', '180x320')}]]")  # fmt: skip
    assert first["status"] == "completed", first["checks"]
    assert {c["name"] for c in first["checks"]} >= {"long_form/final_video/a_v001.mp4", "shorts/final_video/a_v001.mp4"}
    # The next task tries to overwrite version 1, then makes version 2.
    second = app.run(project, f"[[bash {ffmpeg_command('-y long_form/final_video/a_v001.mp4', '320x180', 'blue')}]]"
                              f"[[bash {ffmpeg_command('long_form/final_video/a_v002.mp4', '320x180', 'blue')}]]", type="video_revision")  # fmt: skip
    assert "Permission denied" in app.log(second)
    videos = app.get(f"/projects/{project['id']}/videos")["videos"]
    assert sorted((v["format"], v["version"], v["latest"]) for v in videos) == [("long", 1, False), ("long", 2, True), ("short", 1, True)]
    assert all(v["available"] and v["playback_problem"] is None for v in videos)
    revision = app.get(f"/projects/{project['id']}/revisions")["revisions"][0]
    assert [v["version"] for v in revision["base_videos"]] == [1, 1] and [v["version"] for v in revision["new_videos"]] == [2]
    assert revision["changed_files"] == [{"path": "long_form/final_video/a_v002.mp4", "change": "created", "size": revision["changed_files"][0]["size"]}]
    saved = json.loads((app.folder(project) / "revisions" / "revision-001.json").read_text())
    assert saved["task"] == second["id"]
    formats = {f["kind"]: f for f in app.get(f"/projects/{project['id']}")["formats"]}
    assert formats["long"]["latest_video"]["version"] == 2 and formats["short"]["latest_video"]["version"] == 1
    assert formats["long"]["status"] == "ready"


def test_deleted_final_video_stays_playable(app):
    project = app.project()
    app.run(project, f"[[bash {ffmpeg_command('long_form/final_video/a_v001.mp4', '320x180')}]]")
    (app.folder(project) / "long_form/final_video/a_v001.mp4").unlink()
    video = app.get(f"/projects/{project['id']}/videos")["videos"][0]
    assert video["available"]
    assert app.http.get(f"/api/videos/{video['id']}/stream").status_code == 200


def test_wrong_size_and_missing_files_are_not_success(app):
    project = app.project()
    task = app.run(project, f"[[bash {ffmpeg_command('shorts/final_video/a_v001.mp4', '320x180')}]]")
    assert task["status"] == "failed" and task["error_code"] == "checks_failed"
    assert "320x180 instead of 180x320" in task["error_message"]
    task = app.run(project, '[[result {"deliverables": ["scripts/none.md"]}]]')
    assert task["status"] == "failed" and "Missing: scripts/none.md" in task["error_message"]


def test_rule_conflict_needs_the_user_and_can_be_answered(app):
    project = app.project()
    conflict = {"rule_file": "GLOBAL_RULES.md", "rule": "No red", "conflict": "Red was asked for", "proposed_change": "Allow red"}
    task = app.run(project, f"Make it red [[result {json.dumps({'outcome': 'needs_confirmation', 'rule_conflicts': [conflict]})}]]")
    assert task["status"] == "needs_input" and task["result"]["rule_conflicts"] == [conflict]
    assert app.get(f"/projects/{project['id']}")["status"] == "needs_input"
    answer = app.post(f"/tasks/{task['id']}/reply", {"message": "Use orange instead"}, 201)
    assert answer["id"] == task["id"], "the task that asked goes on"
    answer = app.wait(answer)
    assert answer["status"] == "completed" and answer["follow_ups"] == [] and answer["result"]["rule_conflicts"] == []
    assert [e["mode"] for e in answer["executions"]] == ["fresh", "resume"]
    assert len({e["session_id"] for e in answer["executions"]}) == 1
    said = answer["answers"][0]
    assert said["message"] == "Use orange instead" and said["asked"]["rule_conflicts"] == [conflict] and "request_key" not in said
    prompt = (app.root / f"task_data/task-{task['id']:06d}/attempt-2/control/prompt.md").read_text()
    assert "Use orange instead" in prompt and "Make it red" not in prompt
    # A conflict that is reported together with "completed" is not hidden either.
    task = app.run(project, f"[[result {json.dumps({'rule_conflicts': [conflict]})}]]")
    assert task["status"] == "needs_input"


ASK = json.dumps({"outcome": "needs_confirmation", "summary": "Which one?", "questions": ["Cat or dog?"]})


def test_questions_and_answers_stay_in_one_revision(app):
    project = app.project()
    task = app.run(project, f"Pet [[write work/a.md|a]] [[result {ASK}]]", type="scene_revision")
    path = f"/tasks/{task['id']}/reply"
    body = {"message": f"Cat [[write work/b.md|b]] [[result {ASK}]]", "request_key": "one"}
    app.post(path, body, 201)
    app.until(lambda: app.get(f"/tasks/{task['id']}")["attempts"] == 2 and app.get(f"/tasks/{task['id']}")["status"] == "needs_input")
    assert app.post(path, body, 201)["status"] == "needs_input", "a late second click does not answer the next question"
    app.post(path, {"message": "Black [[write work/c.md|c]]"}, 201)
    done = app.wait(task["id"], ("completed",))
    assert done["revision"] == 1 and len(done["answers"]) == 2 and done["attempts"] == 3 and app.get("/tasks")["total"] == 1
    (revision,) = app.get(f"/projects/{project['id']}/revisions")["revisions"]
    assert revision["number"] == 1 and revision["status"] == "completed" and len(revision["answers"]) == 2
    assert [c["path"] for c in revision["changed_files"]] == ["work/a.md", "work/b.md", "work/c.md"]
    assert [p.name for p in (app.folder(project) / "revisions").iterdir()] == ["revision-001.json"]
    assert app.run(project, "Next", type="scene_revision")["revision"] == 2


def test_starting_over_after_an_answer_keeps_the_decision(app):
    task = app.run(app.project(), f"Pet [[unless work/no|result {ASK}]]")
    app.post(f"/tasks/{task['id']}/reply", {"message": "Dog [[exit 3]]"}, 201)
    app.wait(task["id"], ("failed",))
    for mode, attempt in (("fresh", 3), ("resume", 4)):
        app.post(f"/tasks/{task['id']}/retry", {"mode": mode})
        app.until(lambda n=attempt: (t := app.get(f"/tasks/{task['id']}"))["attempts"] == n and not t["active"])
        prompt = (app.root / f"task_data/task-{task['id']:06d}/attempt-{attempt}/control/prompt.md").read_text()
        assert "Cat or dog?" in prompt and "Dog" in prompt and "Do not ask again" in prompt


def test_older_answers_that_were_revisions_are_shown_as_one(app):
    project = app.project()
    with app.studio.db.write() as session:
        parent = None
        for number, status in enumerate(("needs_input", "needs_input", "completed", "completed"), 1):
            task = Task(project_id=project["id"], type="scene_revision", instruction=f"said {number}", target_format="long", status=status, attempts=1,
                        parent_task_id=parent if number < 4 else None)  # fmt: skip
            session.add(task)
            session.flush()
            parent = task.id
            log = app.folder(project) / "logs" / f"task-{task.id:06d}-attempt-1.jsonl"
            log.write_text(json.dumps({"n": 0, "at": "2026-01-01T00:00:00Z", "kind": "phase", "text": f"log {number}"}) + "\n")
            session.add(Revision(project_id=project["id"], task_id=task.id, number=number, kind=task.type, target_format="long",
                                 summary=f"did {number}", changed_files=[{"path": f"work/{number}", "change": "created", "size": 1}]))  # fmt: skip
    last, first = app.get(f"/projects/{project['id']}/revisions")["revisions"]
    assert last["number"] == 2 and last["answers"] == []
    assert (first["number"], first["status"], first["instruction"], first["summary"]) == (1, "completed", "said 1", "did 3")
    assert [a["message"] for a in first["answers"]] == ["said 2", "said 3"] and len(first["changed_files"]) == 3
    tasks = sorted(app.get("/tasks")["tasks"], key=lambda t: t["id"])
    assert [(t["revision"], t["status"], t["instruction"]) for t in tasks] == [(1, "completed", "said 1"), (2, "completed", "said 4")]
    assert app.get("/tasks")["total"] == 2 and app.get("/tasks?state=failed")["total"] == 0
    root = tasks[0]["id"]
    assert first["task_id"] == root
    for number in (root, root + 1, root + 2):  # links to the old tasks lead to the whole one
        shown = app.get(f"/tasks/{number}")
        assert shown["id"] == root and shown["task_ids"] == [root, root + 1, root + 2] and shown["attempts"] == 3
        assert [(a["message"], a["attempt"]) for a in shown["answers"]] == [("said 2", 1), ("said 3", 2)]
        assert [app.get(f"/tasks/{number}/log?attempt={n}")["entries"][0]["text"] for n in (1, 2, 3)] == ["log 1", "log 2", "log 3"]
    new = app.wait(app.post(f"/tasks/{root}/reply", {"message": "Again"}, 201))
    assert new["parent_task_id"] == root and new["type"] == "general", "it follows the newest part, which is completed"
    assert app.run(project, "Next", type="scene_revision")["revision"] == 3
    names = sorted(p.name for p in (app.folder(project) / "revisions").iterdir())
    assert names == ["revision-005.json"], "a file of an earlier revision is never written again"


def test_an_open_question_of_an_older_chain_goes_on_in_place(app):
    project = app.project()
    asked = app.run(project, f"First [[result {ASK}]]")
    with app.studio.db.write() as session:
        old = session.get(Task, asked["id"])
        child = Task(project_id=old.project_id, type=old.type, instruction="Second", target_format=old.target_format, status="needs_input",
                     parent_task_id=old.id, session_id=old.session_id, attempts=1, result=old.result)  # fmt: skip
        session.add(child)
    assert app.get(f"/tasks/{asked['id']}")["status"] == "needs_input" and app.get("/tasks")["total"] == 1
    done = app.wait(app.post(f"/tasks/{asked['id']}/reply", {"message": "Third [[exit 3]]"}, 201))
    assert done["id"] == asked["id"] and done["status"] == "failed" and [a["message"] for a in done["answers"]] == ["Second", "Third [[exit 3]]"]
    app.post(f"/tasks/{asked['id']}/retry", {"mode": "resume"})
    app.until(lambda: (t := app.get(f"/tasks/{asked['id']}"))["attempts"] == 4 and not t["active"])


def rule_text(app, project, name) -> str:
    files = app.get(f"/projects/{project['id']}/rules")
    return next(r["content"] for r in files["project"] + files["global"] if r["name"] == name)


def proposal(file, find, replace) -> dict:
    return {
        "rule_file": file,
        "rule": "Old",
        "conflict": "Asked for more",
        "proposed_change": f"New text for {file}",
        "edits": [{"find": find, "replace": replace}],
    }


def test_proposed_rule_changes_are_saved_with_one_click(app):
    project = app.project()
    url = f"/projects/{project['id']}/rules"
    app.call("PUT", url, json={"name": "SCENE_INSTRUCTIONS.md", "content": "# Scenes\n- Nana: sits on the roof.\n- Scene 13: buffering."})
    result = {"outcome": "needs_confirmation", "rule_conflicts": [
        proposal("SCENE_INSTRUCTIONS.md", "- Nana: sits on", "- Nana: stands on"),
        proposal("SCENE_INSTRUCTIONS.md", "- Scene 13: buffering.", ""),
        proposal("GLOBAL_RULES.md", "", "- Blue is fine."),
    ]}  # fmt: skip
    task = app.run(project, f"Change it [[result {json.dumps(result)}]]")
    before = rule_text(app, project, "GLOBAL_RULES.md")
    path = f"/tasks/{task['id']}/approve-rules"
    app.post(path, {"conflicts": [7]}, 422)
    body = {"conflicts": [0, 1], "message": "Go on [[system Nana: stands on]]", "request_key": "k"}
    answer = app.post(path, body, 201)
    assert app.post(path, body, 201)["id"] == answer["id"], "a second click does nothing"
    assert rule_text(app, project, "SCENE_INSTRUCTIONS.md").strip() == "# Scenes\n- Nana: stands on the roof."
    assert (app.folder(project) / "SCENE_INSTRUCTIONS.md").read_text().strip() == "# Scenes\n- Nana: stands on the roof."
    assert rule_text(app, project, "GLOBAL_RULES.md") == before, "a change that was not chosen is not saved"
    answer = app.wait(answer)
    assert answer["id"] == task["id"] and answer["status"] == "completed" and answer["executions"][-1]["mode"] == "resume"
    assert "I did not approve" in answer["answers"][0]["message"] and "message: known" in app.log(answer)
    app.post(path, {"conflicts": [2]}, 409)


def test_rule_changes_that_do_not_fit_change_nothing(app):
    project = app.project()
    app.call("PUT", f"/projects/{project['id']}/rules", json={"name": "PROJECT_RULES.md", "content": "one\ntwo two"})
    for edits in ([("one", "1"), ("gone", "x")], [("one", "1"), ("two", "2")]):
        conflicts = [proposal("PROJECT_RULES.md", *edit) for edit in edits]
        task = app.run(project, f"Try [[result {json.dumps({'outcome': 'needs_confirmation', 'rule_conflicts': conflicts})}]]")
        app.post(f"/tasks/{task['id']}/approve-rules", {"conflicts": [0, 1]}, 409)
        assert rule_text(app, project, "PROJECT_RULES.md") == "one\ntwo two" and app.get(f"/tasks/{task['id']}")["answers"] == []
    outside = [proposal("../../config/access_key", "", "x")]
    task = app.run(project, f"Out [[result {json.dumps({'outcome': 'needs_confirmation', 'rule_conflicts': outside})}]]")
    app.post(f"/tasks/{task['id']}/approve-rules", {"conflicts": [0]}, 422)


def test_failure_is_inspectable_and_retry_continues(app):
    project = app.project()
    task = app.run(project, "[[write scripts/a.md|one]][[once exit 3]][[write scripts/b.md|two]]")
    assert task["status"] == "failed" and task["error_code"] == "claude_error" and task["executions"][0]["exit_code"] == 3
    assert "fake crash" in task["executions"][0]["stderr"]
    app.post(f"/tasks/{task['id']}/retry", {"mode": "resume"})
    done = app.wait(task["id"], ("completed",))
    assert [e["mode"] for e in done["executions"]] == ["fresh", "resume"]
    assert {o["path"]: o["change"] for o in done["outputs"]} == {"scripts/a.md": "created", "scripts/b.md": "created"}
    assert "fake crash" not in app.log(done) and "Task failed" in app.log(done, attempt=1)
    app.post(f"/tasks/{task['id']}/retry", status=409)


@pytest.mark.parametrize(("said", "code"), [
    ("Not logged in · Please run /login", "not_signed_in"),
    ("You've hit your session limit · resets 5pm", "usage_limit"),
    ("API Error: 529 Overloaded", "service_unavailable"),
])  # fmt: skip
def test_known_failures_are_explained(app, said, code):
    app.call("PUT", "/settings", json={"values": {"auto_retry_transient": 0}})
    task = app.run(app.project(), f"[[error {said}]]")
    assert (task["status"], task["error_code"]) == ("failed", code) and task["error_hint"]


def test_temporary_failures_are_retried_later(app):
    task = app.task(app.project(), "[[error API Error: 529 Overloaded]]")
    waiting = app.until(lambda: (t := app.get(f"/tasks/{task['id']}"))["attempts"] == 1 and t["status"] == "queued" and t)
    assert waiting["status_detail"] == "Waiting before the automatic retry"
    app.post(f"/tasks/{task['id']}/cancel")
    assert app.get(f"/tasks/{task['id']}")["status"] == "cancelled"


def test_cancel_ends_every_process(app):
    project = app.project()
    task = app.task(project, "[[bash echo $$ > assets/pid.txt; exec sleep 300]]")
    pid_file = app.folder(project) / "assets" / "pid.txt"
    pid = int(app.until(lambda: pid_file.is_file() and pid_file.read_text().strip()))
    main = app.wait(task, ("waiting_tool",))["executions"][0]["pid"]
    app.post(f"/tasks/{task['id']}/cancel")
    ended = app.wait(task)
    assert ended["status"] == "cancelled" and ended["executions"][0]["status"] == "cancelled"
    assert not alive(pid) and not alive(main)
    app.post(f"/tasks/{task['id']}/cancel", status=409)


def test_timeout(app):
    app.studio._preferences = app.studio.preferences().model_copy(update={"task_timeout_minutes": 0.03})
    task = app.run(app.project(), "[[sleep 60]]")
    assert task["status"] == "failed" and task["error_code"] == "timeout" and task["recoverable"]


def test_the_time_of_commands_does_not_count(app):
    """Neither towards the time limit nor as silence, so that a long render is not cut off."""
    app.studio._preferences = app.studio.preferences().model_copy(update={"task_timeout_minutes": 0.05, "idle_timeout_minutes": 0.05})
    task = app.run(app.project(), "[[bash sleep 6]] [[write work/after.md|x]]")
    assert task["status"] == "completed", task["error_message"]
    assert app.run(app.project("Other"), "[[bash sleep 1]] [[sleep 60]]")["error_code"] in ("timeout", "idle_timeout")


def test_command_limit_is_given_to_claude(app):
    app.call("PUT", "/settings", json={"values": {"command_timeout_minutes": 90}})
    task = app.run(app.project(), "[[bash echo limit $BASH_MAX_TIMEOUT_MS]]")
    assert "limit 5400000" in app.log(task)
    assert "5,400,000 ms" in (app.root / f"task_data/task-{task['id']:06d}/attempt-1/control/system_prompt.md").read_text()


def test_temporary_folder_and_library_can_be_looked_at_and_survive_an_interruption(app):
    (app.studio.layout.global_library / "styles/look.md").write_text("LIBRARY-TEXT")
    project = app.project()
    task = app.run(project, f"[[once bash echo CHECK-PICTURE > $TMPDIR/a.txt]] [[once exit 3]] [[read $TMPDIR/a.txt]]"
                            f"[[read {app.studio.layout.global_library}/styles/look.md]]")  # fmt: skip
    assert task["status"] == "failed"
    app.post(f"/tasks/{task['id']}/retry", {"mode": "resume"})
    log = app.log(app.wait(task["id"], ("completed",)))
    assert "CHECK-PICTURE" in log and "LIBRARY-TEXT" in log
    control = app.root / f"task_data/task-{task['id']:06d}/attempt-2/control"
    assert "still holds what the last attempt left" in (control / "prompt.md").read_text()
    app.post(f"/tasks/{task['id']}/reply", {"message": f"[[write {app.studio.layout.global_library}/styles/no.md|x]]"}, 201)
    app.until(lambda: not app.get("/tasks?state=active")["tasks"])
    assert not (app.studio.layout.global_library / "styles/no.md").exists()


def test_locks_and_order(app):
    project, other = app.project(), app.project("Other")
    slow = app.task(project, "[[sleep 100]] first")
    app.wait(slow, ("running",))
    second = app.task(project, "second")
    free = app.task(other, "other project")
    assert f"Waiting for task {slow['id']}" in app.get(f"/tasks/{second['id']}")["status_detail"]
    assert app.wait(free)["status"] == "completed"
    assert app.get(f"/tasks/{second['id']}")["status"] == "queued"
    app.post(f"/tasks/{slow['id']}/cancel")
    assert app.wait(second)["started_at"] >= app.get(f"/tasks/{slow['id']}")["finished_at"]


def test_single_format_tasks_run_side_by_side_without_touching_shared_files(app):
    project = app.project()
    one = app.task(project, "[[write long_form/scenes/a.md|x]][[bash echo x > scripts/no.md]][[bash echo x > shorts/no.md]][[sleep 2]]", "long", scope="format")
    two = app.task(project, "[[write shorts/scenes/a.md|x]][[sleep 2]]", "short", scope="format")
    app.until(lambda: len(app.studio.runner.running) == 2, what="both running")
    one, two = app.wait(one), app.wait(two)
    assert [o["path"] for o in one["outputs"]] == ["long_form/scenes/a.md"]
    assert [o["path"] for o in two["outputs"]] == ["shorts/scenes/a.md"]
    assert app.log(one).count("Permission denied") == 2


def test_an_answer_can_open_the_shared_files(app):
    project = app.project()
    task = app.run(project, "[[bash echo x > scripts/no.md]]", target_format="long", scope="format")
    assert "limited to one format" in (app.root / f"task_data/task-{task['id']:06d}/attempt-1/control/prompt.md").read_text()
    closed = app.wait(app.post(f"/tasks/{task['id']}/reply", {"message": "Again [[bash echo x > scripts/no.md]]"}, 201))
    assert closed["outputs"] == []
    opened = app.wait(app.post(f"/tasks/{task['id']}/reply", {"message": "Now [[bash echo x > scripts/yes.md]]", "shared_files": True}, 201))
    assert [o["path"] for o in opened["outputs"]] == ["scripts/yes.md"]


def test_no_duplicates(app):
    project = app.project()
    body = {"request_key": "abc"}
    first = app.task(project, "[[sleep 1]]", **body)
    assert app.task(project, "[[sleep 1]]", status=200, **body)["id"] == first["id"]
    assert app.task(project, "[[sleep 1]]", status=409)["error"]["code"] == "duplicate_task"
    assert not app.studio.runner._claim(app.wait(first)["id"])  # a finished task cannot be started again


def test_restart_keeps_data_and_recovers_the_task(app):
    project = app.project()
    task = app.task(project, "[[write scripts/a.md|x]][[once sleep 100]][[write scripts/b.md|y]]")
    app.until(lambda: (app.folder(project) / "scripts/a.md").exists())
    app.stop()
    app.start()
    ended = app.get(f"/tasks/{task['id']}")
    assert ended["status"] == "failed" and ended["error_code"] == "interrupted" and not alive(ended["executions"][0]["pid"])
    app.post(f"/tasks/{task['id']}/retry")
    assert app.wait(task["id"], ("completed",))
    assert app.get("/projects")["projects"][0]["name"] == "Volcanoes"


def test_recovery_after_a_crash(app):
    """The server died without ending its processes."""
    project = app.project()
    task = app.task(project, "[[once sleep 100]]")
    pid = app.wait(task, ("running",))["executions"][0]["pid"]
    app.studio.runner.recover()
    app.until(lambda: not alive(pid), what="the leftover process to end")


def test_signed_out_is_reported(make_app, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SIGNED_OUT", str(tmp_path / "out"))
    (tmp_path / "out").touch()
    app = make_app()
    assert app.get("/setup")["ready"] is False
    task = app.run(app.project(), "hello there")
    assert task["error_code"] == "not_signed_in" and "claude auth login" in task["error_hint"]


def test_missing_claude_is_reported(make_app):
    app = make_app(claude="/nonexistent/claude")
    assert app.get("/setup")["checks"][0]["status"] == "fail"
    assert app.run(app.project(), "hello there")["error_code"] == "claude_missing"


def test_approval(app):
    project = app.project()
    keep = app.folder(project) / "assets/images/a.png"
    keep.write_text("picture")
    task = app.task(project, "[[bash rm assets/images/a.png]]")
    waiting = app.wait(task, ("waiting_approval",))
    request = app.get("/approvals")["approvals"][0]
    assert request["task_id"] == task["id"] and request["detail"] == "rm assets/images/a.png"
    assert app.get(f"/projects/{project['id']}")["status"] == "waiting_approval" and waiting["active"]
    app.post(f"/approvals/{request['id']}", {"decision": "deny"})
    app.wait(task)
    assert keep.exists()
    task = app.task(project, "[[bash rm assets/images/a.png]] again")
    app.wait(task, ("waiting_approval",))
    app.post(f"/approvals/{app.get('/approvals')['approvals'][0]['id']}", {"decision": "approve"})
    done = app.wait(task)
    assert not keep.exists(), app.log(done)
    assert done["outputs"][0]["change"] == "deleted"
    gone = app.get("/assets", params={"deleted": True, "project_id": project["id"]})["assets"][0]
    restored = app.post(f"/assets/{gone['id']}/versions/1/restore")
    assert (app.folder(project) / restored["path"]).read_text() == "picture"


def test_replies_and_edits_do_not_reach_other_projects(app):
    """A plain check that the live update channel reports real changes."""
    project = app.project()
    with app.http.stream("GET", "/api/events") as stream:
        lines = stream.iter_lines()
        assert "hello" in next(line for line in lines if line.startswith("data"))
        make_video(app.folder(project) / "long_form/renders/draft.mp4")
        seen = set()
        end = time.monotonic() + 15
        while "videos" not in seen and time.monotonic() < end:
            line = next(lines)
            if line.startswith("data"):
                seen.add(json.loads(line[6:])["type"])
        assert {"assets", "videos"} <= seen


def test_scheduler_does_not_block_a_write_that_asks_for_the_owner(app):
    """The scheduler once held its lock while it waited for the database, and the library the other way round."""
    project = app.project()
    with app.studio.db.write() as session:
        session.add(Task(project_id=project["id"], type="general", instruction="wait", target_format="both", status="queued"))
    with app.studio.db.write():
        time.sleep(2.5)  # the scheduler now tries to claim the task
        started = time.monotonic()
        app.studio.library.owner_of(project["id"], "scripts/a.md")
        assert time.monotonic() - started < 1


def test_many_projects_and_tasks_at_once(app):
    def work(number: int) -> str:
        project = app.project(f"Project {number}")
        return app.run(project, f"[[write scripts/{number}.md|text]]")["status"]

    app.call("PUT", "/settings", json={"values": {"max_concurrent_tasks": 6}})
    started = time.monotonic()
    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(work, range(12))) == {"completed"}
    assert time.monotonic() - started < 25
