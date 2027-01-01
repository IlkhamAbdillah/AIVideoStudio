"""Restrictions are tested through the real sandbox and the real HTTP server."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pytest
from conftest import make_video

from avs import media
from avs.config import AGENT_TOOLS, Env, Layout
from avs.errors import StudioError
from avs.paths import inside, scan
from avs.policy import Rules, commands_in, judge_command, judge_file
from avs.sandbox import check_readonly_path, landlock_abi
from avs.security import redact


def test_sandbox_blocks_everything_outside_the_workspace(app, tmp_path):
    other, project = app.project("Other"), app.project()
    secret = app.folder(other) / "scripts" / "secret.md"
    secret.write_text("SECRET-TEXT")
    task = app.run(project, f"""
        [[bash cat {secret}]]
        [[bash cat {app.root}/config/access_key]]
        [[bash cat {app.root}/database/studio.db]]
        [[bash cat ~/.claude.json {Path.home()}/.claude.json {Path.home()}/.claude/.credentials.json]]
        [[bash ls {Path.home()}]]
        [[bash echo x > {app.folder(other)}/scripts/new.md]]
        [[bash echo x > {tmp_path}/outside.txt]]
        [[bash echo x > PROJECT_RULES.md]]
        [[bash echo x > references/characters/x.md]]
        [[bash echo x > production_state.json]]
        [[bash python3 -c "open('PROJECT_RULES.md','w')"]]
        [[bash ln -s {secret} assets/link.md; cat assets/link.md]]
        [[bash env]]""")  # fmt: skip
    log = app.log(task)
    assert "SECRET-TEXT" not in log and app.studio.key not in log and "sk-ant-test" not in log and "ANTHROPIC_API_KEY" not in log
    assert log.count("denied") >= 11, log
    assert not (tmp_path / "outside.txt").exists() and not (app.folder(other) / "scripts/new.md").exists()
    assert "Rules for this project only" in (app.folder(project) / "PROJECT_RULES.md").read_text()
    # The link was created, but it is neither listed nor served.
    assert not any(a["path"].endswith("link.md") for a in app.get("/assets")["assets"])


@pytest.mark.skipif(not Path("/run/docker.sock").exists(), reason="Docker is not installed")
def test_sandbox_hides_the_docker_socket(app):
    code = "import socket; s=socket.socket(socket.AF_UNIX); s.connect('/run/docker.sock'); print('CONN' + 'ECTED')"
    task = app.run(app.project(), f'[[bash python3 -c "{code}"]]')
    assert "CONNECTED" not in app.log(task) and "Error" in app.log(task)


def test_a_task_cannot_reach_the_api_or_approve_itself(app):
    url = app.url
    task = app.run(app.project(), f"""
        [[bash curl -s -X POST {url}/api/approvals/1 -H "Origin: {url}" -H "Content-Type: application/json" -d '{{"decision":"approve"}}']]
        [[bash curl -s {url}/api/projects -H "Authorization: Bearer $AVS_TASK_TOKEN"]]
        [[bash curl -s {url}/api/auth/session]]""")  # fmt: skip
    log = app.log(task)
    assert log.count("login_required") >= 2 and '"signed_in":false' in log


def test_file_tools_follow_the_same_limits(app):
    project = app.project()
    task = app.run(project, "[[write PROJECT_RULES.md|changed]][[write ../evil.md|x]][[write scripts/ok.md|x]]")
    assert [o["path"] for o in task["outputs"]] == ["scripts/ok.md"]
    assert "protected for this task" in app.log(task) and "only write inside their own project" in app.log(task)


def test_studio_command_works_inside_the_sandbox(app):
    project = app.project()
    make_video(app.folder(project) / "long_form/renders/wrong.mp4", size="200x200")
    task = app.run(project, """
        [[bash studio next-version --format long]]
        [[bash cd long_form && studio probe renders/wrong.mp4]]
        [[bash studio check --format long long_form/renders/wrong.mp4]]
        [[bash studio voice list]]
        [[bash studio capabilities]]
        [[bash studio probe ../../../etc/passwd]]""")  # fmt: skip
    log = app.log(task)
    assert "long_form/final_video/volcanoes_long_v001.mp4" in log and '"width": 200' in log and "instead of 320x180" in log
    assert "No voice provider is available" in log and '"ffmpeg"' in log and "inside the project folder" in log


def test_landlock_is_active_here():
    assert landlock_abi() >= 1


def test_sandbox_refuses_to_start_when_it_cannot_protect(tmp_path):
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"rw": []}))  # "ro" is missing
    done = subprocess.run(["python3", "-I", AGENT_TOOLS / "sandbox_exec.py", policy, "--", "echo", "ran"], capture_output=True, text=True)
    assert done.returncode == 125 and "ran" not in done.stdout


# ---- command policy ----

RULES = Rules(Path("/p"), Path("/t"))


@pytest.mark.parametrize(("command", "action"), [
    ("ffmpeg -i a.wav b.mp3", "allow"),
    ("echo 'rm -rf /' > notes.txt", "allow"),
    ("python3 draw.py && ls -la", "allow"),
    ("rm -f $TMPDIR/frame.png", "allow"),
    ("rm /t/a.png /t/b.png", "allow"),
    ("chmod +x work/run.sh", "allow"),
    ("cat > a.py <<'EOF'\nimport os  # don't rm this; sudo\nEOF\npython3 a.py", "allow"),
    ("rm -rf assets", "ask"),
    ("rm /t/../p/assets/a.png", "ask"),
    ("cd assets; rm a.png", "ask"),
    ("ls | xargs rm", "ask"),
    ("find assets -name '*.png' -delete", "ask"),
    ("find assets -exec rm {} +", "ask"),
    ("bash -c 'rm -rf assets'", "ask"),
    ("echo $(rm a.png)", "ask"),
    ("FOO=1 /bin/rm a.png", "ask"),
    ("timeout 5 rm a.png", "ask"),
    ("chmod 644 long_form/final_video/a.mp4", "ask"),
    ("pkill node", "ask"),
    ("npm install remotion", "ask"),
    ("python3 -m pip install manim", "ask"),
    ("npx remotion render", "ask"),
    ("sudo apt install x", "deny"),
    ("true && docker run x", "deny"),
    ("ssh host", "deny"),
    ("git push origin main", "deny"),
    ("claude -p hi", "deny"),
    ("/mnt/c/Windows/System32/cmd.exe /c dir", "deny"),
    ("nohup sleep 100 &", "deny"),
])  # fmt: skip
def test_command_policy(command, action):
    assert judge_command(command, RULES).action == action


def test_command_policy_details(tmp_path):
    assert commands_in("a; b | c") == [["a"], ["b"], ["c"]]
    assert judge_command("rm 'unclosed", RULES).action == "ask"
    offline = Rules(Path("/p"), Path("/t"), allow_web=False)
    assert judge_command("curl https://example.com", offline).action == "deny"
    relaxed = Rules(Path("/p"), Path("/t"), confirm_deletes=False, confirm_installs=False)
    assert judge_command("rm a && npm install", relaxed).action == "allow"
    (tmp_path / "work/video/node_modules/.bin").mkdir(parents=True)
    (tmp_path / "work/video/node_modules/.bin/remotion").touch()
    assert judge_command("npx remotion render", Rules(tmp_path, Path("/t"))).action == "allow"
    assert judge_file("Read", "/etc/passwd", RULES, [], []).action == "deny"


# ---- paths ----


@pytest.mark.parametrize("bad", ["../x", "/etc/passwd", "a/../../x", "a\\..\\x", "a\0b", "link/x"])
def test_paths_stay_inside(tmp_path, bad):
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(tmp_path)
    with pytest.raises(StudioError):
        inside(root, bad)


def test_readonly_folders_are_checked(tmp_path):
    layout = Layout(tmp_path / "data")
    layout.create()
    material = tmp_path / "material"
    material.mkdir()
    assert check_readonly_path(str(material), layout) == material
    project = layout.projects / "project-001-x"
    project.mkdir()
    (layout.projects / ".trash/old").mkdir(parents=True)
    assert check_readonly_path(str(project), layout) == project
    assert check_readonly_path(r"\\wsl.localhost\Ubuntu" + str(project).replace("/", "\\"), layout) == project
    trash = str(layout.projects / ".trash/old")
    for bad in ("/", "/home", str(Path.home()), str(Path.home() / ".claude"), str(tmp_path), str(layout.database), str(layout.projects), trash,
                "relative", str(tmp_path / "none")):  # fmt: skip
        with pytest.raises(StudioError):
            check_readonly_path(bad, layout)


def test_opening_a_folder_needs_confirmation_and_works(app, tmp_path):
    material = tmp_path / "material"
    material.mkdir()
    (material / "facts.txt").write_text("LAVA-FACT")
    body = {"values": {"extra_readonly_paths": [str(material)]}}
    assert app.call("PUT", "/settings", 409, json=body)["error"]["code"] == "confirmation_required"
    app.call("PUT", "/settings", json={**body, "confirm": True})
    task = app.run(app.project(), f"[[bash cat {material}/facts.txt]][[bash echo x > {material}/new.txt]]")
    assert "LAVA-FACT" in app.log(task) and not (material / "new.txt").exists()


def test_another_project_can_be_opened_for_reading(app):
    other, project = app.project("Other"), app.project()
    folder = app.folder(other)
    (folder / "scripts/facts.md").write_text("CABLE-FACT")
    windows = r"\\wsl.localhost\Ubuntu" + str(folder).replace("/", "\\")
    app.call("PUT", "/settings", json={"values": {"extra_readonly_paths": [windows]}, "confirm": True})
    assert app.get("/settings")["values"]["extra_readonly_paths"] == [str(folder)]
    task = app.run(project, f"[[bash cat {folder}/scripts/facts.md]][[bash echo x > {folder}/scripts/new.md]]")
    assert "CABLE-FACT" in app.log(task) and not (folder / "scripts/new.md").exists()
    prompt = next((app.root / "task_data").glob(f"task-{task['id']:06d}/attempt-1/control/prompt.md")).read_text()
    assert f"- `{folder}`" in prompt
    # Its folder is moved away on deletion. Tasks of other projects go on without it.
    app.studio.delete_project(other["id"], "Other")
    assert app.run(project, "[[bash echo still-works]]")["status"] == "completed"


# ---- HTTP ----


def test_access_protection(app):
    plain = httpx.Client(base_url=app.url, trust_env=False)
    assert plain.get("/api/health").status_code == 200
    for path in ("/api/projects", "/api/settings", "/api/events", "/api/docs", "/api/openapi.json", "/api/agent/capabilities"):
        assert plain.get(path).status_code == 401, path
    assert plain.get("/api/projects", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert plain.get("/api/health", headers={"Host": "evil.example"}).status_code == 421
    origin = {"Origin": app.url}
    assert plain.post("/api/auth/login", json={"key": "wrong"}, headers=origin).status_code == 401
    assert plain.post("/api/auth/login", json={"key": app.studio.key}, headers=origin).status_code == 200
    assert plain.get("/api/projects").status_code == 200
    assert plain.post("/api/backups", headers=origin).status_code == 201
    # A page on another site, or on another local port, cannot use the cookie.
    for bad in ({}, {"Origin": "https://evil.example"}, {"Origin": "http://127.0.0.1:1"}, {"Origin": "null"}):
        assert plain.post("/api/backups", headers=bad).status_code == 403


def test_key_link_sets_a_cookie(app):
    response = httpx.get(f"{app.url}/open", params={"key": app.studio.key}, trust_env=False)
    assert response.status_code == 303 and response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "samesite=strict" in cookie.lower() and app.studio.key not in cookie
    assert "set-cookie" not in httpx.get(f"{app.url}/open", params={"key": "wrong"}, trust_env=False).headers
    assert (app.root / "config/access_key").stat().st_mode & 0o777 == 0o600


def test_files_from_tasks_cannot_run_as_pages(app):
    project = app.project()
    folder = app.folder(project) / "assets/images"
    (folder / "x.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
    (folder / "x.html").write_text("<script>alert(1)</script>")
    app.post("/reconcile")
    for a in app.get("/assets", params={"q": "assets/images/x"})["assets"]:
        response = app.http.get(f"/api/assets/{a['id']}/content")
        assert "sandbox" in response.headers["content-security-policy"] and response.headers["x-content-type-options"] == "nosniff"
        assert not response.headers["content-type"].startswith("text/html")


def test_browsing_and_opening_stay_inside_the_project(app):
    project = app.project()
    (app.folder(project) / "assets/way-out").symlink_to("/etc")
    for bad in ("..", "/etc", "assets/way-out"):
        app.get(f"/projects/{project['id']}/assets", 422, params={"path": bad})
        app.call("POST", f"/projects/{project['id']}/open-folder", 422, params={"path": bad})


def test_no_personal_data_from_claude_in_responses(app):
    assert "private@example.com" not in json.dumps(app.get("/diagnostics", params={"refresh": True}))


def test_redaction():
    text = "key sk-ant-api03-abcdefghijkl and GEMINI_API_KEY=abcdef123456 and Authorization: Bearer abcdefghijklmnopqrst"
    clean = redact(text)
    for part in ("abcdefghijkl", "abcdef123456"):
        assert part not in clean
    assert redact("tokens: 12, a normal sentence") == "tokens: 12, a normal sentence"


def test_remote_binding_must_be_chosen():
    with pytest.raises(ValueError, match="reachable from other computers"):
        Env(_env_file=None, host="0.0.0.0")
    with pytest.raises(ValueError, match="reachable"):
        Env(_env_file=None, host="0.0.0.0", allow_remote=True, require_login=False)


def test_second_instance_is_refused(app):
    from avs.studio import Studio

    with pytest.raises(SystemExit):
        Studio(app.env)


def test_scan_ignores_links_and_dependencies(tmp_path):
    for name in ("a.txt", "node_modules/b.txt", ".git/c", "work/cache/d", "logs/e", "sub/logs/f.txt"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()
    (tmp_path / "l").symlink_to("a.txt")
    assert set(scan(tmp_path)) == {"a.txt", "sub/logs/f.txt"}
    assert media.kind_of("x.MP4") == "video"
