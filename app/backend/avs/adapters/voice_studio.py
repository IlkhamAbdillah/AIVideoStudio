"""AI Voice Studio, through its documented REST API or, when that is not running, its `voice` command.

Contract: docs/API_REFERENCE.md and docs/CLI_REFERENCE.md of AI Voice Studio.
Its database and folders are never touched. Generated audio is copied out
through the API, or from the paths that the command reports.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..config import REPO, Env, is_loopback
from ..errors import StudioError
from .base import Health, SoundProvider, VoiceProvider

WAIT_SECONDS = 900
LIST_SECONDS = 300  # the first list of a large sound folder on a Windows drive takes minutes; later ones are quick
SIBLING = REPO.parent / "ttsStudio"


class VoiceStudio(VoiceProvider, SoundProvider):
    name = "voice_studio"
    title = "AI Voice Studio"
    about = "Narration, and your stored sound effects and music."

    def __init__(self, env: Env, config: Callable[[], dict]) -> None:
        self.env, self.config = env, config
        found = SIBLING / ".venv/bin/voice"
        self.cli = env.voice_cli or (str(found) if found.is_file() else shutil.which("voice") or "")
        self.token_file = env.voice_token_file or str(SIBLING / "data/.runtime/token")

    @property
    def url(self) -> str:
        return (self.config().get("url") or self.env.voice_url).rstrip("/")

    @property
    def transport(self) -> str:
        return self.config().get("transport") or "auto"

    # ---- transport ----

    def _http(self, method: str, path: str, *, timeout: float = 30, **kwargs) -> httpx.Response:
        headers = {}
        if method != "GET":
            if not is_loopback(urlsplit(self.url).hostname or ""):
                raise StudioError("voice_remote", "The Voice Studio token is only sent to this computer.", status=502,
                                  hint="Use a 127.0.0.1 address for AI Voice Studio.")  # fmt: skip
            try:
                headers["Authorization"] = f"Bearer {Path(self.token_file).read_text('ascii').strip()}"
            except OSError:
                raise StudioError(
                    "voice_token_missing", "The access token of AI Voice Studio could not be read.", status=502,
                    hint="Set AVS_VOICE_TOKEN_FILE to <its data folder>/.runtime/token and restart.",
                ) from None  # fmt: skip
        try:
            with httpx.Client(trust_env=False, timeout=timeout) as client:
                response = client.request(method, f"{self.url}/api/v1{path}", headers=headers, **kwargs)
        except httpx.HTTPError as error:
            raise StudioError("voice_unreachable", f"AI Voice Studio did not answer at {self.url}.", status=502,
                              hint="Start it (python3 start.py in its folder), or check the address in Integrations.",
                              details=type(error).__name__) from None  # fmt: skip
        if response.is_error:
            self._raise(response)
        return response

    @staticmethod
    def _raise(response: httpx.Response) -> None:
        try:
            problem = response.json()["error"]
        except (ValueError, KeyError, TypeError):
            problem = {"code": f"http_{response.status_code}", "message": "AI Voice Studio returned an unexpected answer."}
        raise StudioError(f"voice_{problem.get('code', 'error')}", problem.get("message", "Voice request failed."),
                          status=502, hint=problem.get("hint"))  # fmt: skip

    def _command(self, *arguments: str, timeout: float = 60) -> dict:
        if not self.cli or not os.access(self.cli, os.X_OK):
            raise StudioError("voice_unreachable", "AI Voice Studio is not running and its `voice` command was not found.",
                              status=502, hint="Start AI Voice Studio, or set AVS_VOICE_CLI.")  # fmt: skip
        try:
            done = subprocess.run([self.cli, *arguments, "--json"], capture_output=True, text=True, timeout=timeout,
                                  stdin=subprocess.DEVNULL)  # fmt: skip
            data = json.loads(done.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            raise StudioError("voice_command_failed", f"The voice command failed: {type(error).__name__}.", status=502) from None
        if done.returncode != 0 or data.get("ok") is False:
            problem = data.get("error") or {}
            raise StudioError(f"voice_{problem.get('code', 'error')}", problem.get("message", "The voice command failed."),
                              status=502, hint=problem.get("hint"))  # fmt: skip
        return data

    def _api_up(self) -> bool:
        try:
            return self._http("GET", "/health", timeout=3).status_code == 200
        except StudioError:
            return False

    def _use_api(self) -> bool:
        """Decide once per operation. 'auto' prefers the running service."""
        if self.transport == "api":
            return True
        if self.transport == "cli":
            return False
        return self._api_up() or not self.cli

    # ---- interface ----

    def health(self) -> Health:
        if self.transport != "cli":
            try:
                data = self._http("GET", "/health", timeout=3).json()
                facts = {"transport": "REST API", "url": self.url, "version": data.get("version")}
                if not Path(self.token_file).is_file():
                    return Health("limited", "Running, but its access token was not found, so audio cannot be generated.",
                                  "Set AVS_VOICE_TOKEN_FILE to <its data folder>/.runtime/token.", facts)  # fmt: skip
                return Health("ready", f"Running at {self.url}.", "", facts)
            except StudioError as error:
                if self.transport == "api":
                    return Health("unavailable", error.message, error.hint or "")
        if self.cli and os.access(self.cli, os.X_OK):
            facts = {"transport": "voice command", "command": self.cli}
            return Health("ready", "The service is not running, so its `voice` command is used instead.", "", facts)
        return Health("unavailable", f"AI Voice Studio did not answer at {self.url}, and its command was not found.",
                      "Start AI Voice Studio, or correct its address in Integrations.")  # fmt: skip

    def voices(self, search: str = "", language: str = "") -> list[dict]:
        data = self._http("GET", "/voices").json() if self._use_api() else self._command("voice", "list")
        keep = ("id", "name", "language", "additional_languages", "character_description", "provider_voice_id", "tags")
        voices = [{k: v[k] for k in keep if v.get(k)} for v in data.get("voices", [])]
        wanted = [w.lower() for w in (search, language) if w]
        return [v for v in voices if all(w in json.dumps(v, ensure_ascii=False).lower() for w in wanted)]

    def generate(self, *, project_key, project_name, scene, text, voice, language, style, pace, target) -> dict:
        fields = {"voice": voice, "language": language, "style": style, "pace": pace}
        if self._use_api():
            return self._generate_api(project_key, project_name, scene, text, fields, target)
        try:
            self._command("project", "create", project_name, "--id", project_key)
        except StudioError as error:
            if error.code not in ("voice_conflict", "voice_output_exists", "voice_already_exists"):
                raise
        arguments = ["generate", text, "--project", project_key, "--scene", scene]
        for name, value in fields.items():
            if value:
                arguments += [f"--{name}", value]
        data = self._command(*arguments, timeout=WAIT_SECONDS)
        outputs = data.get("outputs") or []
        if not outputs:
            raise StudioError("voice_no_audio", "AI Voice Studio reported success but no audio file.", status=502)
        shutil.copyfile(outputs[0], target)
        return {"transport": "cli", "voice_scene": scene}

    def _generate_api(self, project_key, project_name, scene, text, fields, target) -> dict:
        try:
            self._http("POST", "/projects", json={"id": project_key, "name": project_name})
        except StudioError as error:
            if error.code != "voice_conflict":
                raise
        body = {"project_id": project_key, "scene_id": scene, "text": text, "voice_id": fields["voice"],
                "language": fields["language"], "style": fields["style"], "pace": fields["pace"]}  # fmt: skip
        job = self._http("POST", "/generate", json={k: v for k, v in body.items() if v}).json()
        deadline = time.monotonic() + WAIT_SECONDS
        while job["status"] in ("queued", "running"):
            if time.monotonic() > deadline:
                raise StudioError("voice_timeout", "AI Voice Studio took too long.", status=504)
            time.sleep(0.5)
            job = self._http("GET", f"/jobs/{job['id']}").json()
        result = (job.get("scenes") or [{}])[0]
        if job["status"] != "completed" or not result.get("audio_id"):
            problem = result.get("error") or {}
            raise StudioError(f"voice_{problem.get('code', job['status'])}", problem.get("message", "Generation failed."),
                              status=502, hint=problem.get("hint"))  # fmt: skip
        self._download(f"/audio/{result['audio_id']}/file", {"format": "mp3" if target.suffix == ".mp3" else "wav"}, target)
        return {"transport": "api", "voice_scene": scene}

    def _download(self, path: str, params: dict, target: Path) -> None:
        try:
            with (
                httpx.Client(trust_env=False, timeout=120) as client,
                client.stream("GET", f"{self.url}/api/v1{path}", params=params) as response,
            ):
                if response.is_error:
                    response.read()
                    self._raise(response)
                with target.open("wb") as handle:
                    for chunk in response.iter_bytes(1 << 16):
                        handle.write(chunk)
        except httpx.HTTPError:
            raise StudioError("voice_unreachable", "The audio could not be downloaded from AI Voice Studio.", status=502) from None

    def sounds(self, kind: str, search: str = "") -> list[dict]:
        if self._use_api():
            data = self._http("GET", f"/sounds/{kind}", params={"search": search} if search else {}, timeout=LIST_SECONDS).json()
        else:
            data = self._command(kind, "list", *(["--search", search] if search else []), timeout=LIST_SECONDS)
        # Paths stay out: they are outside the project, and the task copies sounds by name.
        return [{k: v for k, v in s.items() if "path" not in k and "folder" not in k} for s in data.get("items", [])]

    def copy_sound(self, kind: str, name: str, target: Path) -> None:
        if self._use_api():
            return self._download(f"/sounds/{kind}/file", {"name": name}, target)
        found = next((s for s in self._command(kind, "list", timeout=LIST_SECONDS).get("items", []) if s.get("name") == name), None)
        if not found or not found.get("path"):
            raise StudioError("voice_not_found", f"There is no stored sound named {name}.", status=404)
        shutil.copyfile(found["path"], target)

    def guide(self, health: Health) -> str:
        if health.status != "ready":
            return ""
        return """Narration comes from AI Voice Studio. It uses the user's Google quota, so reuse finished audio.
  studio voice list
  studio voice generate --text-file scripts/scene_001.txt --voice VOICE_ID --language en-US --style "warm, curious" --out assets/audio/scene_001_v1.wav
  studio sound list --kind sfx|music [--search whoosh]
    There can be thousands of sounds, so always search. Without --search the first call can take minutes.
  studio sound copy --kind sfx --name whoosh.wav --out assets/sfx/whoosh.wav
Text is spoken word for word (at most 8,000 characters). Directions go in --style. --pace is slow, normal or fast."""
