"""A real server on a free port, with a temporary data folder and the fake Claude."""

from __future__ import annotations

import os
import socket
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn

from avs.app import create_app
from avs.config import Env
from avs.studio import Studio

FAKE = Path(__file__).parent / "fake_bin" / "claude"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class App:
    """A running installation. `stop` and `start` imitate closing and opening the program."""

    def __init__(self, root: Path, **env) -> None:
        self.root = root
        self.options = {
            "voice_url": "http://127.0.0.1:9",
            "comfyui_url": "http://127.0.0.1:9",
            "voice_cli": "/nonexistent",
            "blender_bin": "/nonexistent",
            **env,
        }
        self.start()

    def start(self) -> None:
        port = free_port()
        self.env = Env(_env_file=None, data_root=self.root, port=port, claude_bin=str(self.options.get("claude", FAKE)),
                       **{k: v for k, v in self.options.items() if k != "claude"})  # fmt: skip
        self.studio = Studio(self.env)
        self.studio.load.windows = False  # no PowerShell for every test
        self.server = uvicorn.Server(uvicorn.Config(create_app(self.env, self.studio), port=port, log_level="warning", timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{port}"
        self.http = httpx.Client(base_url=self.url, headers={"Authorization": f"Bearer {self.studio.key}"}, timeout=60, trust_env=False)
        for _ in range(100):
            try:
                if self.http.get("/api/health").status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.05)
        raise RuntimeError("the test server did not start")

    def stop(self) -> None:
        self.http.close()
        self.server.should_exit = True
        self.thread.join(30)
        assert not self.thread.is_alive()

    def call(self, method: str, path: str, status: int = 200, **kwargs):
        response = self.http.request(method, f"/api{path}", **kwargs)
        assert response.status_code == status, f"{method} {path}: {response.status_code} {response.text}"
        return response.json()

    def get(self, path: str, status: int = 200, **kwargs):
        return self.call("GET", path, status, **kwargs)

    def post(self, path: str, body=None, status: int = 200):
        return self.call("POST", path, status, json=body)

    def project(self, name="Volcanoes", kinds=("long", "short"), **fields) -> dict:
        sizes = {"long": (320, 180), "short": (180, 320)}
        formats = [{"kind": k, "width": sizes[k][0], "height": sizes[k][1], "fps": 25} for k in kinds]
        return self.post("/projects", {"name": name, "formats": formats, **fields}, 201)

    def folder(self, project: dict) -> Path:
        return Path(project["folder"]["path"])

    def task(self, project: dict, instruction: str, target="both", status=201, **fields) -> dict:
        return self.post(f"/projects/{project['id']}/tasks", {"instruction": instruction, "target_format": target, **fields}, status)

    def wait(self, task: dict | int, states=("completed", "planned", "failed", "cancelled", "needs_input"), timeout=40) -> dict:
        number = task if isinstance(task, int) else task["id"]
        return self.until(lambda: (t := self.get(f"/tasks/{number}"))["status"] in states and t, timeout, f"task {number} in {states}")

    def run(self, project: dict, instruction: str, **fields) -> dict:
        return self.wait(self.task(project, instruction, **fields))

    def log(self, task: dict, attempt=None) -> str:
        data = self.get(f"/tasks/{task['id']}/log", params={"attempt": attempt} if attempt else {})
        return "\n".join(f"{e['kind']}: {e['text']}" for e in data["entries"])

    @staticmethod
    def until(check, timeout=20, what="the condition"):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if result := check():
                return result
            time.sleep(0.05)
        raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-0123456789abcdef")
    apps = []

    def make(name="data", **env) -> App:
        app = App(tmp_path / name, **env)
        apps.append(app)
        return app

    (tmp_path / "data").mkdir()
    yield make
    for app in apps:
        if app.thread.is_alive():
            app.stop()


@pytest.fixture
def app(make_app) -> App:
    return make_app()


def make_video(path: Path, size="320x180", seconds=1.0, fps=25, extra=()) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate={fps}:duration={seconds}", "-f", "lavfi", "-i",
         f"sine=duration={seconds}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", *extra, str(path)],
        check=True,
    )  # fmt: skip
    return path


def ffmpeg_command(out: str, size: str, color="red") -> str:
    """The shell command a task would use for a one-second video."""
    return (f"ffmpeg -v error -f lavfi -i color={color}:size={size}:rate=25:duration=1 -f lavfi -i sine=duration=1 "
            f"-c:v libx264 -pix_fmt yuv420p -c:a aac -shortest -movflags +faststart {out}")  # fmt: skip


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
