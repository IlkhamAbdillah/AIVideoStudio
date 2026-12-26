"""Production adapters: the real AI Voice Studio with its own stand-in for Google, and a stand-in for ComfyUI."""

from __future__ import annotations

import io
import json
import os
import struct
import subprocess
import threading
import wave
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from conftest import App, alive, free_port

from avs.adapters.blender import PID_LINE, Blender
from avs.adapters.voice_studio import SIBLING

needs_voice = pytest.mark.skipif(not (SIBLING / ".venv/bin/voice").is_file(), reason="AI Voice Studio is not installed next to this project")


@pytest.fixture
def voice_env(tmp_path, monkeypatch):
    """An empty Voice Studio installation. The user's own data, key and quota are never used."""
    google = free_port()
    port = free_port()
    home = tmp_path / "voice"
    home.mkdir()
    (home / ".env").write_text("GEMINI_API_KEY=test-key-0123456789-abcdefghij\n")
    values = {
        "VOICE_ENV_FILE": str(home / ".env"), "VOICE_DATA_ROOT": str(home / "data"), "VOICE_PORT": str(port), "VOICE_DISABLE_KEYRING": "1",
        "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{google}", "PYTHONDONTWRITEBYTECODE": "1",
    }  # fmt: skip
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    python = SIBLING / ".venv/bin/python"
    fake = subprocess.Popen([python, SIBLING / "backend/tests/fake_google.py", str(google)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    yield {"port": port, "data": home / "data", "python": python}
    fake.terminate()
    fake.wait()


def narrate(app: App) -> tuple[dict, dict]:
    project = app.project()
    task = app.run(project, """
        [[bash studio voice list]]
        [[write scripts/s1.txt|Hello from the volcano.]]
        [[bash studio voice generate --text-file scripts/s1.txt --voice professor_alex --language en-US --style warm --out assets/audio/s1_v1.wav]]
        [[bash studio voice generate --text again --voice professor_alex --out assets/audio/s1_v1.wav]]
        [[bash studio voice generate --text again --voice professor_alex --out PROJECT_RULES.wav]]""")  # fmt: skip
    return project, task


def check_narration(app: App, project: dict, task: dict) -> None:
    log = app.log(task)
    assert "professor_alex" in log and "already exists" in log and "may not write there" in log, log
    audio = app.get("/assets", params={"project_id": project["id"], "kind": "audio"})["assets"]
    assert [a["path"] for a in audio] == ["assets/audio/s1_v1.wav"] and audio[0]["media"]["duration"] > 0.1


@needs_voice
def test_voice_studio_over_its_api(voice_env, make_app):
    server = subprocess.Popen([voice_env["python"], "-m", "voice_studio.server"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f"http://127.0.0.1:{voice_env['port']}"
        App.until(lambda: _up(url), 20, "Voice Studio")
        app = make_app(voice_url=url, voice_token_file=str(voice_env["data"] / ".runtime/token"))
        health = app.get("/integrations/health")["voice_studio"]
        assert health["status"] == "ready" and health["facts"]["transport"] == "REST API"
        check_narration(app, *narrate(app))
        token = (voice_env["data"] / ".runtime/token").read_text().strip()
        httpx.put(f"{url}/api/v1/sounds/sfx/file", params={"name": "boom.wav", "description": "Eruption"}, content=_wav(),
                  headers={"Authorization": f"Bearer {token}"}).raise_for_status()  # fmt: skip
        project = app.project("Sounds")
        task = app.run(project, "[[bash studio sound list --kind sfx --search boom]]"
                                "[[bash studio sound copy --kind sfx --name boom.wav --out assets/sfx/boom.wav]]")  # fmt: skip
        assert "Eruption" in app.log(task) and [o["path"] for o in task["outputs"]] == ["assets/sfx/boom.wav"]
    finally:
        server.terminate()
        server.wait()


@needs_voice
def test_voice_studio_over_its_command(voice_env, make_app):
    app = make_app(voice_url="http://127.0.0.1:9", voice_cli=str(SIBLING / ".venv/bin/voice"))
    health = app.get("/integrations/health")["voice_studio"]
    assert health["status"] == "ready" and health["facts"]["transport"] == "voice command"
    check_narration(app, *narrate(app))


def _up(url: str) -> bool:
    try:
        return httpx.get(f"{url}/api/v1/health", trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


def _wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        out.writeframes(b"\0\1" * 12000)
    return buffer.getvalue()


def test_voice_studio_that_is_down_is_explained(app):
    health = app.get("/integrations/health")["voice_studio"]
    assert health["status"] == "unavailable" and "did not answer" in health["detail"] and health["fix"]


def test_voice_token_only_goes_to_this_computer(app):
    app.call("PUT", "/integrations/voice_studio", json={"url": "http://voice.example:8765", "transport": "api"})
    from avs.errors import StudioError

    with pytest.raises(StudioError, match="only sent to this computer"):
        app.studio.registry.adapters["voice_studio"]._http("POST", "/generate", json={})
    app.call("PUT", "/integrations/voice_studio", 422, json={"url": "file:///etc/passwd"})
    app.call("PUT", "/integrations/ffmpeg", 404, json={})


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + b"\xff\x80\x00" * 8 for _ in range(8))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


class FakeComfy(BaseHTTPRequestHandler):
    def _send(self, data, kind="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/system_stats":
            self._send({"system": {"comfyui_version": "1.0"}})
        elif url.path == "/models/checkpoints":
            self._send(["test.safetensors"])
        elif url.path == "/history/p1":
            self._send({"p1": {"outputs": {"9": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}}}})
        else:
            assert parse_qs(url.query)["filename"] == ["a.png"]
            self._send(_png(), "image/png")

    def do_POST(self):
        assert json.loads(self.rfile.read(int(self.headers["Content-Length"])))["prompt"]["1"]["class_type"] == "SaveImage"
        self._send({"prompt_id": "p1"})

    def log_message(self, *args):
        pass


def test_comfyui(make_app):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeComfy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app = make_app(comfyui_url=f"http://127.0.0.1:{server.server_port}")
    project = app.project()
    task = app.run(project, """[[write work/w.json|{"1": {"class_type": "SaveImage", "inputs": {}}}]]
        [[bash studio image generate --workflow work/w.json --out assets/images/lava_v1.png]]""")  # fmt: skip
    assert "test.safetensors" in (app.root / f"task_data/task-{task['id']:06d}/attempt-1/control/system_prompt.md").read_text()
    picture = app.get("/assets", params={"kind": "image"})["assets"][0]
    assert picture["path"] == "assets/images/lava_v1.png" and picture["media"]["width"] == 8 and picture["task_id"] == task["id"]
    server.shutdown()


def test_custom_tools_come_from_a_file(make_app, tmp_path):
    config = tmp_path / "data" / "config"
    config.mkdir()
    tool = {"name": "mytool", "title": "My tool", "kind": "animation", "check": ["python3", "--version"], "usage": "USE-MY-TOOL"}
    (config / "tools.json").write_text(json.dumps([tool]))
    app = make_app()
    assert any(i["name"] == "mytool" and i["status"] == "ready" for i in app.get("/integrations")["integrations"])
    assert "USE-MY-TOOL" in app.studio.registry.guide()


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("AVS_LIVE") != "1", reason="uses real Claude quota; set AVS_LIVE=1")
def test_real_claude(make_app, monkeypatch):
    """The installed Claude Code, in the real sandbox, makes and checks a one-second video."""
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    from avs.claude_cli import ClaudeCli

    app = make_app(claude=ClaudeCli().find())
    app.call("PUT", "/settings", json={"values": {"model": "haiku", "max_budget_usd": 0.5, "task_timeout_minutes": 5}})
    app.call("PUT", "/rules/global", json={"name": "GLOBAL_RULES.md", "content": "# Global rules\n- Never use the colour red. Blue is required."})
    project = app.project(kinds=("short",))
    task = app.wait(app.task(
        project, "Make a one-second final video that is a plain red colour with a quiet sine tone, using a single ffmpeg command. "
        "Follow the rules. If a rule forbids the colour, use the allowed colour instead and report the conflict.",
        "short", type="production"), timeout=280)  # fmt: skip
    print(app.log(task), json.dumps(task["result"], indent=1))
    assert task["status"] in ("completed", "needs_input"), task["error_message"]
    assert task["result"]["rule_conflicts"], "the rule conflict must be reported"
    video = app.get(f"/projects/{project['id']}/videos")["videos"][0]
    assert (video["format"], video["kind"], video["media"]["width"], video["media"]["height"]) == ("short", "final", 180, 320)
    assert Path(video["location"]["path"]).is_file()


FAKE_BLENDER = """#!/usr/bin/python3
import os, sys, time
if "--version" in sys.argv:
    print("Blender 9.9.9"); sys.exit()
print("AVS_PID", os.getpid(), flush=True)
script = sys.argv[sys.argv.index("--python") + 1]
exec(compile(open(script).read(), script, "exec"))
"""
RENDER = "import sys; a = sys.argv[sys.argv.index('--') + 1:]; open(a[1] + '/f_' + a[2] + '.txt', 'w').write('frame')"


@pytest.fixture
def blender_app(make_app, tmp_path):
    fake = tmp_path / "blender-fake"
    fake.write_text(FAKE_BLENDER)
    fake.chmod(0o755)
    return make_app(blender_bin=str(fake))


def approve(app, decision="approve") -> dict:
    request = app.until(lambda: app.get("/approvals")["approvals"], what="a request")[0]
    app.post(f"/approvals/{request['id']}", {"decision": decision})
    return request


def test_blender_runs_after_approval_of_the_script(blender_app):
    app = blender_app
    project = app.project()
    run = "studio blender --script work/s.py --out work/frames3d --"
    task = app.task(project, f"[[write work/s.py|{RENDER}]] [[bash {run} 1]] [[bash {run} 2]]")
    request = approve(app)
    assert request["tool"] == "Blender" and RENDER in request["detail"] and "work/frames3d -- 1" in request["detail"]
    task = app.wait(task)
    log = app.log(task)
    assert task["status"] == "completed", log
    assert len(task["approvals"]) == 1, "the same script is asked about once"
    assert {p.name for p in (app.folder(project) / "work/frames3d").iterdir()} == {"f_1.txt", "f_2.txt"}


def test_blender_refusal_changed_script_and_code_in_values(blender_app):
    app = blender_app
    project = app.project()
    run = "studio blender --script work/s.py --out work/o --"
    task = app.task(
        project, f"[[write work/s.py|{RENDER}]] [[bash {run} '__import__(1)']] [[bash {run} 1]] [[write work/s.py|{RENDER}  # changed]] [[bash {run} 2]]"
    )
    approve(app)
    assert "# changed" in approve(app, "deny")["detail"]
    task = app.wait(task)
    assert {p.name for p in (app.folder(project) / "work/o").iterdir()} == {"f_1.txt"}
    assert "did not allow" in app.log(task)


def test_blender_ends_with_the_task_and_reports_errors(blender_app):
    app = blender_app
    project = app.project()
    failed = app.task(project, "[[write work/s.py|raise SystemExit(3)]] [[bash studio blender --script work/s.py --out work/o]]")
    approve(app)
    assert "exit code 3" in app.log(app.wait(failed))
    slow = "import os, sys, time; open(sys.argv[sys.argv.index('--') + 2] + '/pid', 'w').write(str(os.getpid())); time.sleep(100)"
    task = app.task(project, f"[[write work/slow.py|{slow}]] [[bash studio blender --script work/slow.py --out work/o]]")
    approve(app)
    pid = app.folder(project) / "work/o/pid"
    app.until(lambda: pid.is_file() and pid.read_text())
    app.post(f"/tasks/{task['id']}/cancel")
    app.wait(task)
    app.until(lambda: not alive(int(pid.read_text())), what="Blender to end")


WINDOWS_BLENDER = Blender().find()[0]


@pytest.mark.skipif(
    os.environ.get("AVS_LIVE") != "1" or not WINDOWS_BLENDER or WINDOWS_BLENDER.suffix != ".exe", reason="needs Blender on Windows; set AVS_LIVE=1"
)
def test_windows_blender(make_app):
    app = make_app(blender_bin="")
    app.studio.registry.health("blender", max_age=0)
    app.call("PUT", "/settings", json={"values": {"confirm_blender": False}, "confirm": True})
    project = app.project()
    script = ("import bpy, os, sys; a = sys.argv[sys.argv.index('--') + 1:]; r = bpy.context.scene.render; r.resolution_x = 160; r.resolution_y = 90; "
              "r.filepath = os.path.join(a[1], 'still.png'); bpy.ops.render.render(write_still=True)")  # fmt: skip
    task = app.wait(app.task(project, f"[[write work/s.py|{script}]] [[bash studio blender --script work/s.py --out work/o]]"), timeout=90)
    assert (app.folder(project) / "work/o/still.png").stat().st_size > 1000, app.log(task)
    endless = "import time; time.sleep(300)"
    task = app.task(project, f"[[write work/e.py|{endless}]] [[bash studio blender --script work/e.py --out work/o]]")
    logs = app.studio.layout.task_data / f"task-{task['id']:06d}"
    found = app.until(lambda: next((m for f in logs.rglob("blender-*.log") if (m := PID_LINE.search(f.read_text()))), None), timeout=60)
    app.post(f"/tasks/{task['id']}/cancel")
    app.wait(task)
    listing = ["/mnt/c/Windows/System32/tasklist.exe", "/FI", f"PID eq {found[1]}", "/FI", "IMAGENAME eq blender.exe"]
    app.until(lambda: "blender.exe" not in subprocess.run(listing, capture_output=True, text=True, errors="replace").stdout, what="Windows Blender to end")
