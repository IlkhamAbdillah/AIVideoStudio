"""Automatic approval, one program at a time, and the load of the computer."""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise

import pytest
from conftest import alive

from avs import load
from avs.turns import Turns

BLENDER = """#!/usr/bin/python3
import os, sys
if "--version" in sys.argv:
    print("Blender 9.9.9"); sys.exit()
print("AVS_PID", os.getpid(), flush=True)
script = sys.argv[sys.argv.index("--python") + 1]
exec(compile(open(script).read(), script, "exec"))
"""
# Notes when it started and ended, so that a test can see whether two ran side by side.
TIMED = ("import sys, time; a = sys.argv[sys.argv.index('--') + 1:]; s = time.time(); time.sleep(0.6); "
         "open(a[1] + '/' + a[2], 'w').write(f'{s} {time.time()}')")  # fmt: skip


@pytest.fixture
def app(make_app, tmp_path):
    fake = tmp_path / "blender-fake"
    fake.write_text(BLENDER)
    fake.chmod(0o755)
    return make_app(blender_bin=str(fake))


def automatic(app, on=True, **values):
    app.call("PUT", "/settings", json={"values": {"auto_approve": on, **values}, "confirm": True})


def side_by_side(folder) -> bool:
    times = sorted(tuple(map(float, f.read_text().split())) for f in folder.iterdir())
    return any(later[0] < earlier[1] for earlier, later in pairwise(times))


def three_at_once(name="s.py") -> str:
    run = f"studio blender --script work/{name} --out work/o --"
    return f"[[write work/{name}|{TIMED}]] [[bash {run} 1 & {run} 2 & {run} 3 & wait]]"


def test_turns_keep_the_order_and_never_wait_for_themselves():
    turns = Turns()
    assert turns.take("a", "blender", 1) and turns.take("a", "blender", 1)
    assert not turns.take("b", "command", 2) and not turns.take("c", "blender", 1)
    turns.release("a")
    assert not turns.take("c", "blender", 1), "b came first"
    assert turns.take("b", "command", 2)
    # The command b may itself have started d, so d must not wait for b, nor for c, which waits for b.
    assert turns.take("d", "blender", 2)
    turns.release("b")
    assert not turns.take("c", "blender", 1)
    turns.release_task(2)
    assert turns.take("c", "blender", 1) and turns.active(1) and not turns.active(2)


def test_a_waiter_that_died_holds_nobody_up(monkeypatch):
    turns = Turns()
    turns.take("a", "command", 1)
    turns.take("dead", "command", 2)
    monkeypatch.setattr("avs.turns.FORGET_AFTER", 0)
    turns.release("a")
    assert turns.take("c", "command", 3)


def test_automatic_approval_needs_confirmation(app):
    error = app.call("PUT", "/settings", 409, json={"values": {"auto_approve": True}})
    assert error["error"]["code"] == "confirmation_required" and not app.get("/approvals")["auto"]
    automatic(app)
    assert app.get("/approvals")["auto"]
    app.call("PUT", "/settings", json={"values": {"auto_approve": False}})


@pytest.mark.parametrize("ask", [True, False])
def test_blender_runs_one_after_the_other(app, ask):
    automatic(app, confirm_blender=ask)
    project = app.project()
    task = app.run(project, three_at_once())
    folder = app.folder(project) / "work/o"
    assert {f.name for f in folder.iterdir()} == {"1", "2", "3"}, app.log(task)
    assert not side_by_side(folder)
    assert {a["status"] for a in task["approvals"]} == ({"auto"} if ask else set())


def test_without_it_programs_still_run_side_by_side(app):
    app.call("PUT", "/settings", json={"values": {"confirm_blender": False}, "confirm": True})
    project = app.project()
    app.run(project, three_at_once())
    assert side_by_side(app.folder(project) / "work/o")


def test_tasks_of_different_projects_take_turns(app):
    automatic(app)
    projects = [app.project(name) for name in ("One", "Two")]
    with ThreadPoolExecutor() as pool:
        tasks = list(pool.map(lambda p: app.run(p, three_at_once()), projects))
    assert {t["status"] for t in tasks} == {"completed"}
    runs = sorted(tuple(map(float, f.read_text().split())) for p in projects for f in (app.folder(p) / "work/o").iterdir())
    assert len(runs) == 6 and all(a[1] <= b[0] for a, b in pairwise(runs))


def test_a_command_that_was_approved_may_start_blender_itself(app):
    automatic(app)
    project = app.project()
    task = app.run(project, f"[[write work/s.py|{TIMED}]] [[write work/x|x]] [[bash rm work/x && studio blender --script work/s.py --out work/o -- 1]] "
                   "[[write work/y|y]] [[bash rm work/y]]")  # fmt: skip
    assert (app.folder(project) / "work/o/1").exists() and not (app.folder(project) / "work/y").exists(), app.log(task)
    assert [a["status"] for a in task["approvals"]] == ["auto"] * 3 and "Approved automatically" in app.log(task)
    assert not app.studio.runner.turns._holders


def test_a_forbidden_command_stays_forbidden(app):
    automatic(app)
    assert "Administrator rights" in app.log(app.run(app.project(), "[[bash sudo ls]]"))


def test_switching_it_on_answers_open_questions_and_off_asks_again(app):
    project = app.project()
    task = app.task(project, three_at_once())
    app.wait(task, ("waiting_approval",))
    app.until(lambda: len(app.get("/approvals")["approvals"]) == 3)
    automatic(app)
    app.until(lambda: len(app.get("/approvals")["approvals"]) < 3)
    automatic(app, on=False)
    app.wait(task, ("waiting_approval",))
    waiting = app.get("/approvals")["approvals"]
    assert waiting
    for request in waiting:
        app.post(f"/approvals/{request['id']}", {"decision": "deny"})
    task = app.wait(task)
    assert {a["status"] for a in task["approvals"]} == {"auto", "denied"}


def test_blender_ends_with_the_command_that_asked_for_it(app):
    automatic(app)
    project = app.project()
    slow = "import os, sys, time; open(sys.argv[sys.argv.index('--') + 2] + '/pid', 'w').write(str(os.getpid())); time.sleep(100)"
    task = app.task(project, f"[[write work/s.py|{slow}]] [[bash timeout 3 studio blender --script work/s.py --out work/o]] [[sleep 4]]")
    pid = app.folder(project) / "work/o/pid"
    app.until(lambda: pid.is_file() and pid.read_text())
    app.until(lambda: not alive(int(pid.read_text())), what="Blender to end")
    assert app.get(f"/tasks/{task['id']}")["active"], "only the command has ended"
    assert app.wait(task)["status"] == "completed"


def test_load_is_measured_while_somebody_looks(app, monkeypatch):
    assert app.get("/load")["samples"] == []
    sample = app.until(lambda: app.get("/load")["samples"], what="a measurement")[-1]
    data = app.get("/load")
    assert data["source"] == "linux" and 0 <= sample["cpu"] <= 100 and 0 < sample["memory"] < data["memory_total"]
    assert abs(sample["at"] - time.time()) < 10
    monkeypatch.setattr(load, "WATCHED_FOR", 0)
    app.until(lambda: not app.studio.load._wanted())


def test_load_falls_back_when_windows_does_not_answer(app, monkeypatch, tmp_path):
    silent = tmp_path / "powershell"
    silent.write_text("#!/bin/sh\nexit 1\n")
    silent.chmod(0o755)
    monkeypatch.setattr(load, "POWERSHELL", silent)
    app.studio.load.windows = True
    time.sleep(load.INTERVAL + 0.5)  # it notices the change while nobody looks
    app.get("/load")
    app.until(lambda: app.get("/load")["samples"], what="a measurement")
    assert app.get("/load")["source"] == "linux"


@pytest.mark.skipif(not (load.on_wsl() and load.POWERSHELL.is_file()), reason="needs Windows")
def test_windows_load():
    reader = load.WindowsReader()
    try:
        cpu, used, total, gpu = reader.read()
    finally:
        reader.close()
    assert gpu is None or 0 <= gpu <= 100
    assert 0 <= cpu <= 100 and 0 < used < total and reader.process.returncode == 0


def test_tasks_and_blender_stay_within_their_share_of_the_processor(app):
    cores = len(os.sched_getaffinity(0))
    app.call("PUT", "/settings", json={"values": {"cpu_percent": 25, "confirm_blender": False}, "confirm": True})
    script = "import sys; a = sys.argv; open(a[a.index('--') + 2] + '/threads', 'w').write(a[a.index('--threads') + 1])"
    project = app.project()
    task = app.run(project, f"[[bash nproc > work/cores]] [[write work/s.py|{script}]] [[bash studio blender --script work/s.py --out work/o]]")
    work = app.folder(project) / "work"
    expected = max(1, cores // 4)
    assert int((work / "cores").read_text()) == expected == int((work / "o/threads").read_text()), app.log(task)
    assert len(os.sched_getaffinity(0)) == cores, "the app itself is not limited"
    prompt = next(app.root.glob("task_data/task-*/attempt-1/control/system_prompt.md")).read_text()
    assert f"You may use {expected} processor cores" in prompt
    app.call("PUT", "/settings", 422, json={"values": {"cpu_percent": 0}})


def test_linux_programs_are_not_forced_onto_the_graphics_card(app):
    log = app.log(app.run(app.project(), "[[bash export GALLIUM_DRIVER=d3d12; touch work/ran]]"))
    assert "crash the whole computer" in log
