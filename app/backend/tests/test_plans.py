"""A new production is planned first, and its steps start when the user says so."""

from __future__ import annotations

from avs.models import Task

THREE = "Script [[write scripts/a.md|one]] --- Render on the graphics card [[write work/b.md|two]] --- Finish [[write work/c.md|three]]"


def plan_of(app, project, text=THREE) -> dict:
    task = app.run(project, text, type="production")
    assert task["status"] == "planned", task
    return task


def start(app, plan, until, status=201) -> dict:
    return app.post(f"/tasks/{plan['id']}/plan/start", {"until": until}, status)


def states(app, plan) -> list:
    return [s["status"] for s in app.get(f"/tasks/{plan['id']}")["plan"]["steps"]]


def test_a_production_only_plans_at_first(app):
    project = app.project()
    task = plan_of(app, project, f"[[try write work/x.md|x]] [[try bash touch work/y.md]] {THREE}")
    assert task["outputs"] == [] and not (app.folder(project) / "work/x.md").exists() and not (app.folder(project) / "work/y.md").exists()
    assert "only plans" in app.log(task)
    steps = task["plan"]["steps"]
    assert [s["number"] for s in steps] == [1, 2, 3] and [s["load"] for s in steps] == ["light", "gpu", "light"]
    assert states(app, task) == [None, None, None] and task["plan"]["next"] == 1
    assert app.get(f"/projects/{project['id']}")["status"] == "planned"
    assert [t["id"] for t in app.get("/overview")["attention"]] == [task["id"]]
    settings = (app.root / f"task_data/task-{task['id']:06d}/attempt-1/control/settings.json").read_text()
    assert '"Read"' in settings and '"Bash"' not in settings


def test_the_kernel_stops_a_plan_from_writing(app, monkeypatch):
    from avs.policy import Decision

    monkeypatch.setattr("avs.policy.judge_file", lambda *a: Decision("allow"))
    project = app.project()
    plan_of(app, project, "[[try write work/x.md|x]] Work")
    assert not (app.folder(project) / "work/x.md").exists()


def test_steps_run_one_at_a_time_or_up_to_a_chosen_one(app):
    project = app.project()
    plan = plan_of(app, project)
    first = app.wait(start(app, plan, 1))
    assert first["status"] == "completed" and [o["path"] for o in first["outputs"]] == ["scripts/a.md"]
    assert first["executions"][0]["mode"] == "resume" and first["executions"][0]["session_id"] == plan["executions"][0]["session_id"]
    prompt = (app.root / f"task_data/task-{first['id']:06d}/attempt-1/control/prompt.md").read_text()
    assert "Carry out step 1 only" in prompt and "(later, not now)" in prompt
    assert states(app, plan) == ["completed", None, None] and app.get("/tasks?state=active")["tasks"] == []
    app.post(f"/tasks/{plan['id']}/plan/start", {"until": 1}, 422)
    start(app, plan, 3)
    app.until(lambda: states(app, plan) == ["completed"] * 3)
    root = app.folder(project)
    assert (root / "work/b.md").exists() and (root / "work/c.md").exists()
    start(app, plan, 3, 409)
    assert app.get(f"/projects/{project['id']}")["plan"] is None


def test_a_production_for_one_format_can_still_write_shared_files(app):
    """Its script and sound belong in the shared folders, also when an older plan was limited to the format."""
    project = app.project()
    plan = app.run(project, THREE, type="production", target_format="long", scope="format")
    assert plan["scope"] == "project"
    with app.studio.db.write() as session:
        session.get(Task, plan["id"]).scope = "format"
    step = app.wait(start(app, plan, 1))
    assert step["scope"] == "project" and [o["path"] for o in step["outputs"]] == ["scripts/a.md"]


def test_two_clicks_start_a_step_once(app):
    plan = plan_of(app, app.project(), "Slow [[sleep 2]] --- Next [[write work/c.md|x]]")
    assert start(app, plan, 1)["id"] == start(app, plan, 2)["id"]
    app.until(lambda: states(app, plan) == ["completed"] * 2)
    assert app.get("/tasks")["total"] == 3


def test_a_failed_step_holds_back_the_rest(app):
    plan = plan_of(app, project := app.project(), "Fails [[unless work/ok|exit 3]] --- Next [[write work/c.md|x]]")
    assert app.wait(start(app, plan, 2))["status"] == "failed"
    assert states(app, plan) == ["failed", None]
    (app.folder(project) / "work/ok").touch()
    start(app, plan, 2)  # continues the same task, then goes on
    app.until(lambda: states(app, plan) == ["completed"] * 2)
    assert app.get("/tasks")["total"] == 3


def test_a_question_holds_back_the_rest_until_it_is_answered(app):
    plan = plan_of(app, app.project(), 'Asks [[result {"outcome": "partial"}]] --- Next [[write work/c.md|x]]')
    asked = app.wait(start(app, plan, 2))
    assert asked["status"] == "needs_input" and states(app, plan) == ["needs_input", None]
    start(app, plan, 2, 409)
    assert app.post(f"/tasks/{asked['id']}/reply", {"message": "Go on"}, 201)["id"] == asked["id"]
    app.until(lambda: states(app, plan) == ["completed"] * 2)
    assert app.get("/tasks")["total"] == 3


def test_cancelling_or_stopping_ends_the_series(app):
    plan = plan_of(app, project := app.project(), "Slow [[unless work/ok|sleep 30]] --- Next [[write work/c.md|x]] --- Last [[write work/d.md|x]]")
    step = app.wait(start(app, plan, 3), ("running",))
    app.post(f"/tasks/{step['id']}/cancel")
    app.wait(step)
    assert app.get(f"/tasks/{plan['id']}")["plan"]["until"] is None
    (app.folder(project) / "work/ok").touch()
    app.post(f"/tasks/{step['id']}/retry", {"mode": "resume"})
    app.wait(step)
    assert states(app, plan) == ["completed", None, None], "only what was asked for goes on"
    start(app, plan, 3)
    app.post(f"/tasks/{plan['id']}/plan/stop")
    app.until(lambda: states(app, plan)[1] == "completed")
    assert app.get("/tasks?state=active")["tasks"] == [] and states(app, plan)[2] is None


def test_a_plan_can_be_changed_before_it_starts(app):
    plan = plan_of(app, app.project())
    new = app.wait(app.post(f"/tasks/{plan['id']}/reply", {"message": "Shorter [[write work/z.md|z]]"}, 201))
    assert new["status"] == "planned" and new["planning"] and len(new["plan"]["steps"]) == 1
    assert app.get(f"/tasks/{plan['id']}")["plan"]["replaced_by"] == new["id"]
    start(app, plan, 1, 409)
    step = app.wait(start(app, new, 1))
    prompt = (app.root / f"task_data/task-{step['id']:06d}/attempt-1/control/prompt.md").read_text()
    assert "Later the user added: Shorter" in prompt and "Script" in prompt


def shown(app, project):
    return app.get(f"/projects/{project['id']}")["plan"]


def test_another_instruction_closes_a_stopped_plan(app):
    plan = plan_of(app, project := app.project(), "Slow [[unless work/ok|sleep 30]] --- Next [[write work/c.md|x]] --- Last [[write work/d.md|x]]")
    step = app.wait(start(app, plan, 3), ("running",))
    app.post(f"/tasks/{step['id']}/cancel")
    app.wait(step)
    assert shown(app, project)["next"] == 1, "stopping alone keeps the plan"
    app.run(project, "Something else [[write work/x.md|x]]")
    assert shown(app, project) is None
    assert app.get(f"/tasks/{plan['id']}")["plan"]["closed"] and states(app, plan) == ["cancelled", None, None]
    (app.folder(project) / "work/ok").touch()
    app.post(f"/tasks/{step['id']}/retry", {"mode": "resume"})
    app.wait(step)
    assert shown(app, project)["next"] == 2, "going on with a step opens the plan again"
    app.run(project, "A small change [[write work/y.md|x]]")
    assert shown(app, project)["next"] == 2, "a plan that only waits stays open"
    app.post(f"/tasks/{plan['id']}/plan/stop")
    app.run(project, "Another way [[write work/z.md|x]]")
    assert shown(app, project) is None
    app.post(f"/tasks/{plan['id']}/plan/reopen")
    app.run(project, "One more change [[write work/w.md|x]]")
    assert shown(app, project)["next"] == 2


def test_a_closed_plan_can_be_opened_again(app):
    plan = plan_of(app, project := app.project())
    closed = app.post(f"/tasks/{plan['id']}/plan/close")
    assert closed["plan"]["closed"] and shown(app, project) is None
    assert app.get("/overview")["attention"] == [] and app.get(f"/projects/{project['id']}")["status"] == "not_started"
    assert app.post(f"/tasks/{plan['id']}/plan/reopen")["status"] == "planned"
    assert shown(app, project)["next"] == 1 and app.get(f"/projects/{project['id']}")["status"] == "planned"
    app.post(f"/tasks/{plan['id']}/plan/close")
    start(app, plan, 3)
    app.until(lambda: states(app, plan) == ["completed"] * 3)
    app.post(f"/tasks/{plan['id']}/plan/close", status=409)


def test_closing_during_a_step_starts_no_more(app):
    plan = plan_of(app, project := app.project(), "Slow [[sleep 2]] --- Next [[write work/c.md|x]]")
    step = app.wait(start(app, plan, 2), ("running",))
    app.post(f"/tasks/{plan['id']}/plan/close")
    assert app.wait(step)["status"] == "completed"
    assert states(app, plan) == ["completed", None] and shown(app, project) is None


def test_heavy_processor_use_is_reported_with_its_time(app):
    app.studio.heavy.interval = 0.3
    app.call("PUT", "/settings", json={"values": {"cpu_percent": 10}})
    burn = "import multiprocessing as m, os\\ndef f(_):\\n while 1: pass\\nm.Pool(len(os.sched_getaffinity(0))).map(f, [1]*99)"
    task = app.task(app.project(), f"[[bash timeout 5 python3 -c $'{burn}']] [[sleep 4]]")
    item = app.until(lambda: (i := app.get("/heavy")["items"]) and i[0], 15, "the warning")
    assert item["task_id"] == task["id"] and item["kind"] == "cpu" and item["program"].startswith("python") and item["cores"] > 0
    app.until(lambda: not app.get("/heavy")["items"], 15, "the end of the warning")
    log = app.log(app.wait(task))
    assert "Heavy use of the processor began: python" in log and "Heavy use of the processor ended after" in log
    assert any("Heavy use" in a["message"] for a in app.get("/activity?level=warning")["items"])


def test_a_program_on_the_graphics_card_reports_itself(app):
    task = app.task(app.project(), "[[sleep 3]]")
    run = app.until(lambda: (r := app.studio.runner.running.get(task["id"])) and r.process and r)
    with app.studio.heavy.program(run, "Blender runs scene.py"):
        assert [(i["kind"], i["program"]) for i in app.get("/heavy")["items"]] == [("gpu", "Blender runs scene.py")]
    assert app.get("/heavy")["items"] == []
    app.wait(task)
