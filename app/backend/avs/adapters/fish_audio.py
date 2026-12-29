"""Voices of Fish Audio, a paid service on the internet. There are two ways to it, and the user may set up either one.

The connection of the user's own Claude Code (connector.py): Claude calls Fish Audio itself. This module only downloads the result.
An API key that the user pasted in Integrations:

Contract: https://docs.fish.audio/api-reference (GET /apikey/self, GET /model, POST /v1/tts).
The key is a file that only this app can read. Tasks never see it: they use the `studio` command, and this process
calls Fish Audio for them. Only the text to speak and the chosen voice are sent.
"""

from __future__ import annotations

import os
import re
import time
import wave
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..config import Env, Layout
from ..errors import StudioError, invalid
from ..security import never_show
from . import connector
from .base import Health, VoiceProvider

MODEL = "s3-pro"
RATE = 44100
MAX_VOICES = 30
SPEED = {"slow": 0.85, "normal": 1.0, "fast": 1.15}
RETRIES = (2, 5, 10)  # seconds; only for answers that mean that nothing was made
BILLING = "https://fish.audio/app/developers/billing/"
PASTE = "Turn on the connection of your Claude account, or paste a key from https://fish.audio/app/api-keys/, under Integrations."
MAX_DOWNLOAD = 300 << 20


class FishAudio(VoiceProvider):
    name = "fish_audio"
    title = "Fish Audio"
    about = "Narration with voices from the Fish Audio library and your own account. Paid by use."

    def __init__(self, env: Env, layout: Layout, config: Callable[[], dict], listing: Callable[[], str]) -> None:
        self.url, self.config = env.fish_audio_url.rstrip("/"), config
        self.key_file = layout.config / "fish_audio_key"
        self.connector = connector.Connector(listing)
        self._key()

    # ---- key ----

    def _key(self) -> str:
        try:
            key = self.key_file.read_text("ascii").strip()
        except (OSError, UnicodeDecodeError):
            return ""
        never_show(key)
        return key

    @property
    def key_saved(self) -> bool:
        return bool(self._key())

    def save_key(self, key: str) -> None:
        """Only a key that Fish Audio accepts replaces the present one."""
        key = re.sub(r"^bearer\s+", "", key.strip(), flags=re.IGNORECASE)
        if not re.fullmatch(r"[\x21-\x7e]{16,300}", key):
            raise invalid("This does not look like a Fish Audio API key.", "Copy the whole key. Fish Audio shows it only once, when you create it.")
        never_show(key)
        self._request("GET", "/apikey/self", key=key, timeout=15)
        temporary = self.key_file.with_name(f".{self.key_file.name}-{os.urandom(6).hex()}")
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
            handle.write(key)
        temporary.replace(self.key_file)

    def delete_key(self) -> None:
        self.key_file.unlink(missing_ok=True)

    # ---- transport ----

    def _request(self, method: str, path: str, *, key: str = "", timeout: float = 30, **kwargs) -> httpx.Response:
        key = key or self._key()
        if not key:
            raise StudioError("fish_no_key", "No Fish Audio API key is saved.", status=503, hint=PASTE)
        headers = {"Authorization": f"Bearer {key}", **kwargs.pop("headers", {})}
        for wait in (*RETRIES, None):
            try:
                with httpx.Client(timeout=httpx.Timeout(timeout, connect=10)) as client:
                    response = client.request(method, f"{self.url}{path}", headers=headers, **kwargs)
            except httpx.HTTPError as error:
                raise StudioError("fish_unreachable", "Fish Audio did not answer.", status=502, hint="Check the internet connection, then try again.",
                                  details=type(error).__name__) from None  # fmt: skip
            if response.status_code not in (429, 503) or wait is None or method == "GET":
                break
            time.sleep(wait)
        if not response.is_success:
            raise self._problem(response)
        return response

    @staticmethod
    def _problem(response: httpx.Response) -> StudioError:
        try:
            said = str(response.json()["message"])[:500]
        except (ValueError, KeyError, TypeError):
            said = f"HTTP {response.status_code}"
        limit = response.headers.get("x-fish-error-code") == "api_key_spend_limit_exceeded"
        message, hint = {
            401: ("Fish Audio does not accept the API key.", PASTE),
            402: ("The Fish Audio key has reached its spending limit.", "Raise it at https://fish.audio/app/api-keys/.") if limit
            else ("There is no Fish Audio API credit for this model.",
                  f"The user can add API credit at {BILLING} or choose the free model under Integrations. Credit of the Fish Audio app does not count."),
            403: ("The Fish Audio key may not do this.", "It needs the permissions “Text to Speech” and to read models. Change it at https://fish.audio/app/api-keys/."),
            429: ("Fish Audio is busy with other requests of this account.", "Try again later, one request at a time."),
        }.get(response.status_code, (f"Fish Audio refused the request: {said}",
              "Check the voice id and the text." if response.status_code == 400 else None))  # fmt: skip
        return StudioError(f"fish_{response.status_code}", message, status=502, hint=hint, details=said)

    # ---- interface ----

    @property
    def model(self) -> str:
        return self.config().get("model") or MODEL

    def health(self) -> Health:
        """`facts` tell which ways work: `connector` holds the prefix of its tool names, `key` whether the API key makes speech."""
        by_key = self._key_health()
        by_key.facts["key"] = by_key.usable
        if not self.config().get("connector"):
            return by_key
        state = self.connector.state()
        if state.prefix:
            detail = "Claude uses the Fish Audio connection of your Claude account."
            return Health("ready", detail, "", {**by_key.facts, "connector": state.prefix})
        if by_key.usable:
            return Health("limited", f"{state.problem} Claude uses the API key instead.", state.fix, by_key.facts)
        return Health("unavailable", state.problem, state.fix, by_key.facts)

    def forget(self) -> None:
        self.connector.forget()

    def _key_health(self) -> Health:
        if not self.key_saved:
            return Health("unavailable", "No API key is saved.", PASTE)
        try:
            data = self._request("GET", "/apikey/self", timeout=8).json()
        except StudioError as error:
            return Health("unavailable", error.message, error.hint or "")
        facts, scopes = {"model": self.model}, data.get("effective_scopes") or []
        if data.get("spend_limit_exceeded"):
            return Health("unavailable", "The key has reached its spending limit.", "Raise it at https://fish.audio/app/api-keys/.", facts)
        if scopes and "tts:write" not in scopes:
            return Health("unavailable", "The key has no permission for Text to Speech.",
                          "Only a key from https://fish.audio/app/api-keys/ can have it, not one from fish.ai.", facts)  # fmt: skip
        if scopes and "models:read" not in scopes:
            return Health(
                "limited",
                "The key cannot search voices, so voices only work by their id.",
                "Allow it to read models at https://fish.audio/app/api-keys/.",
                facts,
            )
        return Health("ready", f"The key works. Speech is made with the model {self.model}.", "", facts)

    def voices(self, search: str = "", language: str = "") -> list[dict]:
        """The voices of the account, and with a search also the public library."""
        query = {"page_size": MAX_VOICES, **({"title": search} if search else {}), **({"language": language} if language else {})}
        found = [(v, True) for v in self._request("GET", "/model", params={**query, "self": "true"}).json()["items"]]
        if search:
            found += [(v, False) for v in self._request("GET", "/model", params=query).json()["items"]]
        out: dict[str, dict] = {}
        for v, mine in found:
            if v.get("type") == "tts" and v.get("state") == "trained":
                out.setdefault(v["_id"], {
                    "id": v["_id"], "name": v.get("title"), "description": (v.get("description") or "")[:200], "languages": v.get("languages") or [],
                    "tags": (v.get("tags") or [])[:10], "author": (v.get("author") or {}).get("nickname"), "times_used": v.get("task_count"),
                    "own_voice": mine,
                })  # fmt: skip
        return list(out.values())

    def generate(self, *, project_key, project_name, scene, text, voice, language, style, pace, target) -> dict:
        found = re.fullmatch(r"(?:https://fish\.audio/\S*?)?([0-9a-f]{32})(?:[/?#]\S*)?", (voice or "").strip())
        if not found:
            raise invalid(
                "Give the id of a Fish Audio voice with --voice.", "It has 32 characters. Find it with: studio voice list --provider fish_audio --search NAME"
            )
        if style:
            raise invalid("Fish Audio has no --style.", "Write directions into the text in square brackets, for example [whispering].")
        speed = SPEED[pace or "normal"]
        if speed != 1 and self.model.endswith("-free"):
            raise invalid("The free Fish Audio model cannot change the pace.", "Leave out --pace.")
        mp3 = target.suffix.lower() == ".mp3"
        body = {
            "text": text, "reference_id": found[1], "latency": "normal", "sample_rate": RATE,
            # Raw samples: the header of a streamed WAV file does not know its length.
            **({"format": "mp3", "mp3_bitrate": 192} if mp3 else {"format": "pcm"}),
            **({"language": language} if language else {}), **({"prosody": {"speed": speed}} if speed != 1 else {}),
        }  # fmt: skip
        audio = self._request("POST", "/v1/tts", json=body, headers={"model": self.model}, timeout=600).content
        if len(audio) < 1000:
            raise StudioError("fish_no_audio", "Fish Audio returned no sound.", status=502, hint="Check that the text has words to speak.")
        if mp3:
            target.write_bytes(audio)
        else:
            with wave.open(str(target), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(RATE)
                out.writeframes(audio[: len(audio) // 2 * 2])
        return {"provider": self.name, "model": self.model, "voice": found[1], "text_bytes": len(text.encode())}

    def download(self, url: str, target: Path) -> dict:
        """Fetches finished speech. Only from Fish Audio, so that a task cannot use this app to reach another address."""
        with httpx.Client(timeout=60) as client, target.open("wb") as out:
            for _ in range(4):
                if not self._is_ours(url):
                    raise invalid("This is not an address of Fish Audio.", "Give the audio_url from the answer of text_to_speech or get_speech.")
                try:
                    with client.stream("GET", url) as response:
                        if response.is_redirect:
                            url = str(response.url.join(response.headers["location"]))
                            continue
                        if not response.is_success:
                            raise StudioError("fish_download", f"Fish Audio did not give the file: HTTP {response.status_code}.", status=502)
                        for chunk in response.iter_bytes(1 << 16):
                            out.write(chunk)
                            if out.tell() > MAX_DOWNLOAD:
                                raise StudioError("fish_too_large", "The file is too large for narration.", status=502)
                        break
                except httpx.HTTPError as error:
                    raise StudioError("fish_unreachable", "Fish Audio did not answer.", status=502, hint="Try the same command again.",
                                      details=type(error).__name__) from None  # fmt: skip
            else:
                raise StudioError("fish_download", "Fish Audio did not give the file.", status=502)
        with target.open("rb") as handle:
            head = handle.read(12)
        kind = ".wav" if head[:4] == b"RIFF" else ".mp3" if head[:3] == b"ID3" or (head[:1] == b"\xff" and head[1] & 0xE0 == 0xE0) else ""
        if kind and kind != target.suffix.lower():
            raise invalid(f"The file is {kind[1:].upper()} audio.", f"Let the name after --out end in {kind}, and convert it later if you need to.")
        return {"provider": self.name}

    def _is_ours(self, url: str) -> bool:
        if url.startswith(f"{self.url}/"):
            return True
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            return False
        return parts.scheme == "https" and port in (None, 443) and "@" not in parts.netloc and (parts.hostname or "").endswith(".fish.audio")

    def guide(self, health: Health) -> str:
        if prefix := health.facts.get("connector"):
            model = self.config().get("model", "")
            return connector.guide(prefix, "" if model.endswith("-free") else model)
        return self._key_guide() if health.usable else ""

    @staticmethod
    def _key_guide() -> str:
        return """Narration can also come from Fish Audio. It is paid by the length of the text, so reuse finished audio, try a voice with one short
sentence first, and generate each scene once. Use it when the rules or the request name a Fish Audio voice; do not replace that voice by another one.
  studio voice list --provider fish_audio                                    (voices of the user's account; listing is free)
  studio voice list --provider fish_audio --search "deep narrator" [--language en]   (also the public library)
  studio voice generate --provider fish_audio --voice VOICE_ID --text-file scripts/scene_001.txt --out assets/audio/scene_001_v1.wav
--voice takes the id or a fish.audio link of the voice. If a name fits several voices, ask the user which one is meant.
--out may end in .wav or .mp3. --style does not exist here: write directions into the text in square brackets, for example [excited] or [short pause].
--pace is slow, normal or fast. --language only helps to read numbers and dates. The user stores the key; you cannot see it and do not need it."""
