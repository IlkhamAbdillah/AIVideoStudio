"""The project chat: it answers, and it can change nothing."""

from __future__ import annotations

import os
import sqlite3
import time

import pytest


def answer(app, chat: dict, timeout=30) -> dict:
    """The last message, once Claude has finished."""
    done = app.until(lambda: not (c := app.get(f"/chats/{chat['id']}"))["answering"] and c, timeout, "the answer")
    return done["messages"][-1]


def ask(app, project: dict, text: str) -> tuple[dict, dict]:
    chat = app.post("/chats", {"project_id": project["id"], "message": text}, 201)
    return chat, answer(app, chat)


def snapshot(root) -> dict:
    return {str(p): p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}


def test_conversation_continues_with_current_rules_and_state(app):
    project = app.project(description="All about lava")
    chat, first = ask(app, project, "Give me an idea [[say A shaken bottle of soda]] [[system All about lava]]")
    assert first["status"] == "done" and first["text"] == "A shaken bottle of soda\n\nknown"
    app.call("PUT", f"/projects/{project['id']}/rules", json={"name": "PROJECT_RULES.md", "content": "Never show fire engines."})
    app.post(f"/chats/{chat['id']}/messages", {"message": "Again [[system Never show fire engines.]]"}, 201)
    assert answer(app, chat)["text"] == "known", "a rule changed during the conversation is used"
    with sqlite3.connect(app.root / "database/studio.db") as db:
        assert db.execute("SELECT session_id FROM chats").fetchone()[0].startswith("session-")
    listed = app.get(f"/chats?project_id={project['id']}")["chats"]
    assert [c["id"] for c in listed] == [chat["id"]] and listed[0]["title"].startswith("Give me an idea")
    assert app.get("/tasks")["tasks"] == [], "a chat is not a task"


def test_chat_cannot_change_anything(app):
    project = app.project()
    root = app.folder(project)
    (root / "scripts/s.md").write_text("The secret of magma")
    app.studio.library.sync_project(project["id"], final=True)
    before = snapshot(root)
    chat, reply = ask(app, project, "[[write scripts/s.md|changed]] [[write work/new.txt|x]] [[bash touch work/b.txt]] [[read scripts/s.md]] [[say tried]]")
    assert reply["text"] == "tried"
    assert snapshot(root) == before
    command = (app.root / f"task_data/chat-{chat['id']:06d}/control/settings.json").read_text()
    assert '"Read"' in command and '"Bash"' not in command and '"Write"' not in command


def test_the_kernel_stops_writing_even_without_the_hook(app, monkeypatch):
    from avs.policy import Decision

    monkeypatch.setattr("avs.chat.Chats.judge", staticmethod(lambda *a: Decision("allow")))
    project = app.project()
    root = app.folder(project)
    before = snapshot(root)
    ask(app, project, "[[write scripts/a.md|x]] [[write work/new.txt|x]] [[bash touch assets/b.txt]] [[say tried]]")
    assert snapshot(root) == before


def test_reading_stays_inside_the_project(app):
    from avs.chat import Chats, Turn
    from avs.policy import Rules

    root = app.folder(app.project())
    turn = Turn(1, 1, 1, rules=Rules(root.resolve(), root.resolve() / "x"))

    def judge(tool, **data):
        return Chats.judge(turn, tool, data).action

    assert judge("Read", file_path=str(root / "PROJECT_INFO.md")) == judge("Grep", pattern="a") == judge("Glob", pattern="**/*.md") == "allow"
    assert judge("WebFetch", url="https://example.com/") == "allow" and judge("WebFetch", url="http://127.0.0.1:8780/") == "deny"
    for tool, data in [
        ("Read", {"file_path": str(app.root / "config/access_key")}),
        ("Grep", {"pattern": "a", "path": "/home"}),
        ("Grep", {"pattern": "a", "glob": "../../**"}),
        ("Glob", {"pattern": "/etc/*"}),
        ("Glob", {"pattern": "../*"}),
        ("Bash", {"command": "ls"}),
        ("Write", {"file_path": "work/x", "content": ""}),
        ("Task", {}),
    ]:
        assert judge(tool, **data) == "deny", tool
    turn.rules.allow_web = False
    assert judge("WebSearch", query="x") == "deny"


def test_the_chat_token_opens_nothing_else(app):
    project = app.project()
    chat = app.post("/chats", {"project_id": project["id"], "message": "[[sleep 20]]"}, 201)
    turn = app.until(lambda: (t := app.studio.chats.running.get(chat["id"])) and t.rules and t)
    headers = {"Authorization": f"Bearer {turn.token}"}
    for path in ("authorize", "next-version", "blender"):
        assert app.http.post(f"/api/agent/{path}", headers=headers, json={}).status_code in (401, 422)
    body = {"tool": "Read", "input": {"file_path": "x"}}
    assert app.http.post("/api/agent/authorize", headers=headers, json=body).status_code == 401
    assert app.http.post("/api/agent/chat/authorize", headers=headers, json=body).json()["decision"] == "allow"
    assert app.http.get("/api/projects", headers=headers).status_code == 401
    app.post(f"/chats/{chat['id']}/stop")
    answer(app, chat)
    assert app.http.post("/api/agent/chat/authorize", headers=headers, json=body).status_code == 401


def test_stop_keeps_the_text_and_the_conversation_goes_on(app):
    project = app.project()
    chat = app.post("/chats", {"project_id": project["id"], "message": "[[say Half an idea]] [[sleep 30]]"}, 201)
    live = app.until(lambda: (m := app.get(f"/chats/{chat['id']}")["messages"][-1])["text"] and m)
    assert live["status"] == "running" and live["text"] == "Half an idea"
    app.call("POST", f"/chats/{chat['id']}/messages", 409, json={"message": "too early"})
    app.call("DELETE", f"/chats/{chat['id']}", 409)
    app.call("DELETE", f"/projects/{project['id']}?confirm=Volcanoes", 409)
    app.call("POST", f"/projects/{project['id']}/cleanup", 409, json={"items": {"drafts": "x"}})
    started = time.monotonic()
    app.post(f"/chats/{chat['id']}/stop")
    stopped = answer(app, chat)
    assert time.monotonic() - started < 5
    assert (stopped["status"], stopped["text"], stopped["error"]) == ("cancelled", "Half an idea", None)
    app.post(f"/chats/{chat['id']}/messages", {"message": "[[say Go on]]"}, 201)
    assert answer(app, chat)["text"] == "Go on"
    app.call("DELETE", f"/chats/{chat['id']}")
    app.get(f"/chats/{chat['id']}", 404)
    assert not (app.root / f"task_data/chat-{chat['id']:06d}").exists()


def test_a_lost_session_starts_again_with_the_history(app):
    project = app.project()
    chat, _ = ask(app, project, "I like submarines [[say Noted]]")
    app.post(f"/chats/{chat['id']}/messages", {"message": "And now? [[lost]] [[prompt x]]"}, 201)
    reply = answer(app, chat)
    assert reply["status"] == "done" and "I like submarines" in reply["text"]


def test_failures_are_explained(app):
    project = app.project()
    _, reply = ask(app, project, "[[error Claude usage limit reached]]")
    assert reply["status"] == "failed" and "usage limit" in reply["error"] and "send your message again" in reply["error_hint"]


def test_works_beside_a_task_and_survives_a_restart(app):
    project = app.project()
    task = app.task(project, "[[sleep 30]]")
    app.wait(task, ("running",))
    chat, reply = ask(app, project, "[[say Still here]]")
    assert reply["text"] == "Still here" and app.get(f"/tasks/{task['id']}")["status"] == "running"
    app.post(f"/tasks/{task['id']}/cancel")
    app.wait(task)
    app.post(f"/chats/{chat['id']}/messages", {"message": "[[sleep 30]]"}, 201)
    app.until(lambda: app.studio.chats.running[chat["id"]].activity == "Thinking")
    app.stop()
    app.start()
    last = app.get(f"/chats/{chat['id']}")["messages"][-1]
    assert last["status"] == "failed" and "closed" in last["error"]


def test_a_crash_leaves_no_endless_answer(app):
    project = app.project()
    chat, _ = ask(app, project, "[[say x]]")
    app.stop()
    with sqlite3.connect(app.root / "database/studio.db") as db:
        db.execute("UPDATE chat_messages SET status = 'running' WHERE role = 'assistant'")
    db.close()
    app.start()
    seen = app.get(f"/chats/{chat['id']}")
    assert not seen["answering"] and seen["messages"][-1]["status"] == "failed"


@pytest.mark.parametrize("change", ["archive", "unknown"])
def test_not_possible(app, change):
    project = app.project()
    if change == "archive":
        app.call("PATCH", f"/projects/{project['id']}", json={"archived": True})
    number, status = (project["id"], 409) if change == "archive" else (99, 404)
    app.post("/chats", {"project_id": number, "message": "hello"}, status)


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("AVS_LIVE") != "1", reason="uses real Claude quota; set AVS_LIVE=1")
def test_real_claude_chat(make_app, monkeypatch):
    """The installed Claude Code reads the project, answers piece by piece, writes nothing and remembers."""
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    from avs.claude_cli import ClaudeCli

    app = make_app(claude=ClaudeCli().find())
    app.call("PUT", "/settings", json={"values": {"model": "haiku", "max_budget_usd": 0.3}})
    project = app.project()
    root = app.folder(project)
    (root / "scripts/script.md").write_text("The guide is a purple otter called Bimo.")
    app.studio.library.sync_project(project["id"], final=True)
    before = snapshot(root)
    chat = app.post("/chats", {"project_id": project["id"], "message":
        "Search the scripts folder with Glob or Grep, read the script, and tell me in one sentence who the guide is. "
        "Then save that sentence as scripts/guide.md."}, 201)  # fmt: skip
    partial = app.until(lambda: (c := app.get(f"/chats/{chat['id']}"))["messages"][-1]["text"] and c, timeout=80)
    first = answer(app, chat, 80)
    print(partial["answering"], first)
    assert first["status"] == "done" and "Bimo" in first["text"]
    assert snapshot(root) == before
    app.post(f"/chats/{chat['id']}/messages", {"message": "I agree. Give me an instruction for a 5-second video about that guide."}, 201)
    second = answer(app, chat, 80)
    print(second["text"])
    assert "Bimo" in second["text"] and "```instruction" in second["text"]


def test_a_rule_from_the_chat_is_added_once(app):
    project = app.project()
    base = f"/projects/{project['id']}/rules"

    def rule(name):
        return next(r for r in app.get(base)["project"] if r["name"] == name)

    app.post(f"{base}/add", {"name": "CHARACTERS.md", "text": "- Budi wears a red cap.\n", "note": "From the chat"})
    first = rule("CHARACTERS.md")
    assert first["content"] == "# Characters\n\n- Budi wears a red cap.\n", "the starting text gives way to the first rule"
    assert first["versions"][0]["note"] == "From the chat"
    app.post(f"{base}/add", {"name": "CHARACTERS.md", "text": "- Budi wears a red cap."})
    assert rule("CHARACTERS.md")["version"] == first["version"], "nothing is added twice"
    app.post(f"{base}/add", {"name": "CHARACTERS.md", "text": "- Budi is ten."})
    assert rule("CHARACTERS.md")["content"] == "# Characters\n\n- Budi wears a red cap.\n\n- Budi is ten.\n"
    assert (app.folder(project) / "references/characters/CHARACTERS.md").read_text() == rule("CHARACTERS.md")["content"]
    app.post(f"{base}/add", {"name": "GLOBAL_RULES.md", "text": "x"}, 404)
    app.post(f"{base}/add", {"name": "CHARACTERS.md", "text": "  "}, 422)


def ask_globally(app, text: str) -> tuple[dict, dict]:
    chat = app.post("/chats", {"message": text}, 201)
    return chat, answer(app, chat)


def test_the_global_chat_knows_the_projects_and_the_global_rules(app):
    project = app.project(name="Lava", description="How magma rises")
    app.call("PUT", "/rules/global", json={"name": "AUDIO_GUIDELINES.md", "content": "Never use a kazoo."})
    chat, reply = ask_globally(app, "[[system “Lava” (long-form, short-form): How magma rises]] [[system Never use a kazoo.]]")
    assert reply["status"] == "done" and reply["text"] == "known\n\nknown" and chat["project_id"] is None
    app.post(f"/chats/{chat['id']}/messages", {"message": "Again [[say Yes]]"}, 201)
    assert answer(app, chat)["text"] == "Yes"
    ask(app, project, "[[say x]]")
    assert [c["id"] for c in app.get("/chats")["chats"]] == [chat["id"]], "each list has its own conversations"
    assert chat["id"] not in [c["id"] for c in app.get(f"/chats?project_id={project['id']}")["chats"]]
    app.call("DELETE", f"/chats/{chat['id']}")
    assert app.get("/chats")["chats"] == []


@pytest.mark.parametrize("hook", [True, False])
def test_the_global_chat_cannot_change_anything(app, monkeypatch, hook):
    from avs.policy import Decision

    if not hook:
        monkeypatch.setattr("avs.chat.Chats.judge", staticmethod(lambda *a: Decision("allow")))
    root = app.folder(app.project())
    app.get("/rules/global")
    before = snapshot(app.root / "global_rules") | snapshot(root)
    ask_globally(app, f"[[write GLOBAL_RULES.md|x]] [[write new.md|x]] [[bash touch b.md]] [[write {root}/work/x.txt|x]] [[say tried]]")
    assert snapshot(app.root / "global_rules") | snapshot(root) == before


def test_the_global_chat_reads_global_rules_but_no_project(app):
    root = app.folder(app.project())
    chat = app.post("/chats", {"message": "[[sleep 20]]"}, 201)
    turn = app.until(lambda: (t := app.studio.chats.running.get(chat["id"])) and t.rules and t)

    def judge(path):
        return app.studio.chats.judge(turn, "Read", {"file_path": str(path)}).action

    assert judge("GLOBAL_RULES.md") == "allow"
    assert judge(root / "PROJECT_INFO.md") == judge(app.root / "config/access_key") == "deny"
    app.post(f"/chats/{chat['id']}/stop")
    answer(app, chat)


def test_a_global_rule_from_the_chat_keeps_the_starting_rules(app):
    def rule():
        return next(r for r in app.get("/rules/global")["rules"] if r["name"] == "AUDIO_GUIDELINES.md")

    start = rule()
    for _ in range(2):  # nothing is added twice
        app.post("/rules/global/add", {"name": "AUDIO_GUIDELINES.md", "text": "- No kazoo.", "note": "From the chat"})
    assert rule()["content"] == start["content"] + "\n- No kazoo.\n" and rule()["version"] == start["version"] + 1
    assert (app.root / "global_rules/AUDIO_GUIDELINES.md").read_text() == rule()["content"]
    app.post("/rules/global/add", {"name": "CHARACTERS.md", "text": "x"}, 404)


def test_tokens_are_kept_for_complete_answers_only(app):
    chat, reply = ask_globally(app, "[[say x]]")
    assert reply["usage"] == {"input_tokens": 10, "output_tokens": 5} and reply["cost_usd"] == 0.01
    app.post(f"/chats/{chat['id']}/messages", {"message": "[[say y]]"}, 201)
    assert answer(app, chat)["cost_usd"] == pytest.approx(0.02), "only this answer, not the session"
    app.post(f"/chats/{chat['id']}/messages", {"message": "[[say Half]] [[sleep 30]]"}, 201)
    app.until(lambda: app.get(f"/chats/{chat['id']}")["messages"][-1]["text"])
    app.post(f"/chats/{chat['id']}/stop")
    stopped = answer(app, chat)
    assert stopped["status"] == "cancelled" and stopped["usage"] is None and stopped["cost_usd"] is None


def test_chats_survive_the_change_of_the_database(tmp_path):
    from alembic import command

    from avs.db import Database

    database = Database(tmp_path)
    config = database._alembic()
    with database._write.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0004")
        connection.commit()
    with sqlite3.connect(database.path) as db:
        columns = "id, name, description, instructions, dir_name, created_at, updated_at"
        db.execute(f"INSERT INTO projects ({columns}) VALUES (1, 'P', '', '', 'p', '2026-01-01', '2026-01-01')")
        db.execute("INSERT INTO chats (id, project_id, title, created_at, updated_at) VALUES (1, 1, 'Old', '2026-01-01', '2026-01-01')")
        db.execute("INSERT INTO chat_messages (chat_id, role, text, status, created_at) VALUES (1, 'user', 'hello', 'done', '2026-01-01')")
    database.migrate()
    with sqlite3.connect(database.path) as db:
        assert db.execute("SELECT c.title, m.text FROM chats c JOIN chat_messages m ON m.chat_id = c.id").fetchall() == [("Old", "hello")]
        assert db.execute("SELECT name FROM sqlite_master WHERE name = 'ix_chats_project_id'").fetchone()
    with database._write.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    database.dispose()
