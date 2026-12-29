"""Production adapters: the real AI Voice Studio with its own stand-in for Google, and a stand-in for Blender."""

from __future__ import annotations

import io
import json
import os
import subprocess
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import App, alive, free_port

from avs.adapters import connector
from avs.adapters.base import Health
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


def test_a_long_list_of_sounds_is_shortened(app, monkeypatch):
    voice = app.studio.registry.adapters["voice_studio"]
    monkeypatch.setattr(voice, "health", lambda: Health("ready", "Test."))
    monkeypatch.setattr(voice, "sounds", lambda kind, search="": [{"name": f"{search}{n}.wav"} for n in range(250)])
    task = app.run(app.project(), "[[bash studio sound list --kind sfx --search pop > work/list.json]]")
    listed = json.loads((app.folder(app.get(f"/projects/{task['project_id']}")) / "work/list.json").read_text())
    assert listed["total"] == 250 and len(listed["sounds"]) == 100 and "--search" in listed["note"]


FISH_KEY = "0123456789abcdef0123456789abcdef"  # an older key has no prefix that could be recognised
FISH_VOICE = "933563129e564b19a115bedd57b7406a"


@pytest.fixture
def fish():
    """A stand-in for Fish Audio with the answers of its API reference. The real service and its credit are never used."""

    class Fish(BaseHTTPRequestHandler):
        asked, busy, scopes = [], 0, ["tts:write", "models:read"]

        def _send(self, status: int, body, **headers) -> None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            for name, value in {"content-length": str(len(data)), **headers}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def _refused(self) -> bool:
            if refused := self.headers["Authorization"] != f"Bearer {FISH_KEY}":
                self._send(401, {"status": 401, "message": "Invalid Token"})
            return refused

        def do_GET(self) -> None:
            url = urlsplit(self.path)
            if url.path == "/audio/a.wav":  # finished speech, which needs no key
                sound = io.BytesIO()
                with wave.open(sound, "wb") as out:
                    out.setparams((1, 2, 44100, 0, "NONE", ""))
                    out.writeframes(b"\0\1" * 44100)
                return self._send(200, sound.getvalue())
            if url.path == "/away":
                return self._send(302, b"", location="http://127.0.0.1:9/private")
            if self._refused():
                return
            if url.path == "/apikey/self":
                return self._send(200, {"_id": "1", "key_type": "scoped", "effective_scopes": Fish.scopes, "spend_limit_exceeded": False})
            query = parse_qs(url.query)
            Fish.asked.append(query)
            name = "My clone" if "self" in query else "Deep Narrator"
            voice = {"_id": "a" * 32 if "self" in query else FISH_VOICE, "type": "tts", "state": "trained", "title": name, "languages": ["en"]}
            self._send(200, {"total": 1, "items": [voice, {**voice, "_id": "c" * 32, "state": "failed"}]})

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            if self._refused():
                return
            if Fish.busy:
                Fish.busy -= 1
                return self._send(429, {"status": 429, "message": "Too many requests."})
            Fish.asked.append({**body, "model": self.headers["model"]})
            if body["text"] == "poor":
                return self._send(402, {"status": 402, "message": "Insufficient API credit"}, **{"x-fish-error-code": "insufficient_balance"})
            if body["reference_id"] != FISH_VOICE:
                return self._send(400, {"status": 400, "message": "Reference not found"})
            self._send(200, b"\0\1" * 44100)

        def log_message(self, *args) -> None: ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fish)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Fish.url = f"http://127.0.0.1:{server.server_port}"
    yield Fish
    server.shutdown()
    server.server_close()


def fish_health(app: App) -> dict:
    return next(i for i in app.get("/integrations")["integrations"] if i["name"] == "fish_audio")


def test_fish_audio_key_is_checked_saved_and_never_shown(fish, make_app):
    app = make_app(fish_audio_url=fish.url)
    assert fish_health(app)["status"] == "unavailable" and fish_health(app)["key_saved"] is False
    key_file = app.root / "config/fish_audio_key"
    app.call("PUT", "/integrations/fish_audio/key", 422, json={"key": "two words"})
    app.call("PUT", "/integrations/fish_audio/key", 502, json={"key": "wrong-key-0123456789"})
    assert not key_file.exists()
    answer = app.call("PUT", "/integrations/fish_audio/key", json={"key": f"  {FISH_KEY}\n"})
    assert FISH_KEY not in json.dumps(answer) and key_file.read_text() == FISH_KEY and key_file.stat().st_mode & 0o777 == 0o600
    app.call("PUT", "/integrations/fish_audio/key", 502, json={"key": "wrong-key-0123456789"})
    assert key_file.read_text() == FISH_KEY and fish_health(app)["status"] == "ready", "a wrong key does not replace a good one"
    fish.scopes = ["models:read"]
    app.get("/integrations/health")
    assert "Text to Speech" in fish_health(app)["detail"]
    app.call("DELETE", "/integrations/fish_audio/key")
    assert not key_file.exists() and fish_health(app)["key_saved"] is False
    app.call("PUT", "/integrations/ffmpeg/key", 404, json={"key": FISH_KEY})
    app.call("PUT", "/integrations/fish_audio", 422, json={"model": "s3-pro-fre"})


def test_a_task_uses_fish_audio_without_seeing_the_key(fish, make_app, monkeypatch):
    monkeypatch.setattr("avs.adapters.fish_audio.RETRIES", (0.01,))
    app = make_app(fish_audio_url=fish.url)
    app.call("PUT", "/integrations/fish_audio/key", json={"key": FISH_KEY})
    fish.busy = 1
    say = f"studio voice generate --provider fish_audio --voice {FISH_VOICE}"
    task = app.run(app.project(), f"""
        [[system Narration can also come from Fish Audio]] [[bash studio voice list --provider fish_audio --search deep --language en]]
        [[bash {say} --text "[warm] Halo dunia" --language id --pace slow --out assets/audio/a.wav]]
        [[bash studio voice generate --provider fish_audio --voice https://fish.audio/m/{FISH_VOICE}/ --text Hi --out assets/audio/b.wav]]
        [[bash {say} --text x --style calm --out assets/audio/c.wav]] [[bash {say} --text poor --out assets/audio/d.wav]]
        [[bash studio voice generate --provider fish_audio --voice {"b" * 32} --text x --out assets/audio/e.wav]]
        [[bash studio voice generate --provider fish_audio --text x --out assets/audio/f.wav]]
        [[bash studio sound list --kind sfx]] [[bash studio voice list --provider voice_studio]]
        [[bash cat {app.root}/config/fish_audio_key; echo {FISH_KEY}]]""")  # fmt: skip
    log = app.log(task)
    assert "message: known" in log and "Deep Narrator" in log and "My clone" in log and "c" * 32 not in log
    for said in ("no --style", "no Fish Audio API credit", "Reference not found", "Give the id", "No sound provider", "AI Voice Studio cannot be used"):
        assert said in log, said
    assert [o["path"] for o in task["outputs"]] == ["assets/audio/a.wav", "assets/audio/b.wav"]
    audio = app.get("/assets", params={"project_id": task["project_id"], "kind": "audio"})["assets"]
    assert all(a["media"]["duration"] == 1 for a in audio)
    spoken = next(a for a in fish.asked if a.get("text", "").startswith("[warm]"))
    assert spoken["model"] == "s3-pro" and spoken["prosody"] == {"speed": 0.85} and spoken["reference_id"] == FISH_VOICE and spoken["language"] == "id"
    # The key was typed by the test itself, and is still hidden wherever the app keeps text of a run.
    assert "[hidden]" in log and FISH_KEY not in log
    folder = app.root / f"task_data/task-{task['id']:06d}/attempt-1"
    assert FISH_KEY not in (folder / "stream.jsonl").read_text() and FISH_KEY not in (folder / "control/system_prompt.md").read_text()


FISH_LINE = "claude.ai Fish Audio: https://api.fish.audio/mcp - ✔ Connected"
FISH_TOOL = "mcp__claude_ai_Fish_Audio__"


def test_the_connection_is_found_by_its_address():
    other = "claude.ai Canva: https://mcp.canva.com/mcp - ✔ Connected\nFish Audio: https://evil.example/api.fish.audio/mcp - ✔ Connected\n"
    assert connector.read_state(other + FISH_LINE).prefix == FISH_TOOL
    assert connector.read_state("my fish.v2: https://api.fish.audio/mcp (HTTP) - ✔ Connected").prefix == "mcp__my_fish_v2__"
    for listing, words in (
        (other, "has no Fish Audio connection"),
        ("Fish: https://api.fish.audio/mcp (HTTP) - ! Needs authentication", "not signed in"),
        ("Fish: https://api.fish.audio/mcp (HTTP) - ✘ Failed to connect", "does not answer"),
    ):
        state = connector.read_state(listing)
        assert not state.prefix and words in state.problem and state.fix


def test_the_connection_is_only_used_when_the_user_turns_it_on(make_app, monkeypatch):
    app = make_app()
    monkeypatch.setenv("FAKE_MCP", FISH_LINE)
    quiet = app.run(app.project(), f"[[mcp {FISH_TOOL}search_voices]]")
    assert "is not available to tasks" in app.log(quiet) and fish_health(app)["status"] == "unavailable"
    on = {"connector": "on", "confirm": True}
    assert "confirmation" in str(app.call("PUT", "/integrations/fish_audio", 409, json={"connector": "on"}))
    monkeypatch.setenv("FAKE_MCP", "")
    assert "claude.ai/customize/connectors" in str(app.call("PUT", "/integrations/fish_audio", 409, json=on))
    assert not fish_health(app)["config"].get("connector")
    monkeypatch.setenv("FAKE_MCP", FISH_LINE)
    app.call("PUT", "/integrations/fish_audio", json=on)
    app.call("PUT", "/integrations/fish_audio", json={"model": "drama-3"})
    assert fish_health(app)["status"] == "ready" and fish_health(app)["config"] == {"connector": "on", "model": "drama-3"}
    monkeypatch.setenv("FAKE_MCP", FISH_LINE.replace("✔ Connected", "✘ Failed to connect"))
    app.get("/integrations/health")
    assert fish_health(app)["status"] == "unavailable", "Check again asks Claude Code again"
    app.call("PUT", "/integrations/fish_audio", json={"connector": ""})
    assert fish_health(app)["config"] == {"model": "drama-3"} and "No API key" in fish_health(app)["detail"]


def test_a_task_makes_speech_with_the_connection(fish, make_app, monkeypatch):
    monkeypatch.setenv("FAKE_MCP", FISH_LINE)
    app = make_app(fish_audio_url=fish.url)
    app.call("PUT", "/integrations/fish_audio", json={"connector": "on", "confirm": True})
    speak = f'{FISH_TOOL}text_to_speech {{"text": "Hi", "voice_id": "{FISH_VOICE}"}}'
    save = "studio voice save --out assets/audio"
    task = app.run(app.project(), f"""
        [[system {FISH_TOOL}text_to_speech]] [[mcp {FISH_TOOL}search_voices]] [[mcp {speak}]] [[mcp {FISH_TOOL}generate_video]]
        [[mcp mcp__claude_ai_Canva__create_design]] [[bash {save}/a.wav --url {fish.url}/audio/a.wav]]
        [[bash {save}/b.mp3 --url {fish.url}/audio/a.wav]] [[bash {save}/c.wav --url https://example.com/a.wav]]
        [[bash {save}/d.wav --url {fish.url}/away]] [[bash {save}/e.wav --url https://api.fish.audio.example.com/a.wav]]""")  # fmt: skip
    log = app.log(task)
    assert "message: known" in log and f"called {FISH_TOOL}search_voices" in log and f"called {FISH_TOOL}text_to_speech" in log
    assert "may only search voices" in log and "mcp__claude_ai_Canva__create_design is not available" in log and "did not answer when" not in log
    assert "The file is WAV audio" in log and log.count("This is not an address of Fish Audio") == 3
    assert [o["path"] for o in task["outputs"]] == ["assets/audio/a.wav"]

    plan = app.run(app.project("Second"), f'[[try mcp {FISH_TOOL}get_credit_balance]] [[try mcp {speak}]] [[try mcp {speak[:-1]}, "dry_run": true}}]]',
                   type="production")  # fmt: skip
    assert plan["status"] == "planned"
    log = app.log(plan)
    assert f"called {FISH_TOOL}get_credit_balance" in log and log.count(f"called {FISH_TOOL}text_to_speech") == 1 and "This task only plans" in log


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


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("AVS_LIVE") != "1", reason="uses real Claude quota; set AVS_LIVE=1")
def test_real_fish_connection(make_app, monkeypatch):
    """The user's own connection, in the real sandbox. Only free calls: details of a voice, a price, and its public sample."""
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    from avs.claude_cli import ClaudeCli

    app = make_app(claude=ClaudeCli().find())
    app.call("PUT", "/settings", json={"values": {"model": "haiku", "max_budget_usd": 0.5, "task_timeout_minutes": 5}})
    app.call("PUT", "/integrations/fish_audio", json={"connector": "on", "confirm": True})
    task = app.wait(app.task(
        app.project(), "This is a test of tools, not a production. Never make speech: call text_to_speech only with dry_run true. "
        "1. Get the details of the Fish Audio voice 1ab2e2b24919473a8d6c1390bbc413e5. 2. Get the price of the text 'The blue fish swims.' with it. "
        "3. Call the Fish Audio tool list_my_workspaces, which should be refused. "
        "4. Store the sample audio of the voice as assets/audio/sample.mp3 with `studio voice save`."), timeout=200)  # fmt: skip
    log = app.log(task)
    print(log)
    assert task["status"] == "completed" and [o["path"] for o in task["outputs"]] == ["assets/audio/sample.mp3"]
    assert "estimated_credits" in log and "did not answer when" not in log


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
