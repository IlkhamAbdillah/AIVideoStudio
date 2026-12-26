"""ComfyUI, a local image generator. Uses the server routes documented at
https://docs.comfy.org/development/comfyui-server/comms_routes.

A request is a workflow in ComfyUI's API format, because which models and nodes
exist depends entirely on the user's installation.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import httpx

from ..config import Env
from ..errors import StudioError
from .base import Health, ImageProvider

WAIT_SECONDS = 1800


class ComfyUI(ImageProvider):
    name = "comfyui"
    title = "ComfyUI"
    about = "Local image generation."

    def __init__(self, env: Env, config: Callable[[], dict]) -> None:
        self.env, self.config = env, config

    @property
    def url(self) -> str:
        return (self.config().get("url") or self.env.comfyui_url).rstrip("/")

    def _call(self, method: str, path: str, timeout: float = 30, **kwargs) -> httpx.Response:
        try:
            with httpx.Client(trust_env=False, timeout=timeout) as client:
                response = client.request(method, self.url + path, **kwargs)
        except httpx.HTTPError:
            raise StudioError("image_unreachable", f"ComfyUI did not answer at {self.url}.", status=502,
                              hint="Start ComfyUI, or check the address in Integrations.") from None  # fmt: skip
        if response.is_error:
            raise StudioError("image_rejected", "ComfyUI refused the workflow.", status=502, details=response.text[:2000])
        return response

    def health(self) -> Health:
        try:
            system = self._call("GET", "/system_stats", timeout=3).json().get("system", {})
        except (StudioError, ValueError) as error:
            hint = getattr(error, "hint", None) or "Start ComfyUI if you want local image generation."
            return Health("unavailable", f"ComfyUI did not answer at {self.url}.", hint)
        facts = {"url": self.url, "version": system.get("comfyui_version")}
        try:
            facts["models"] = self._call("GET", "/models/checkpoints", timeout=5).json()[:30]
        except (StudioError, ValueError, TypeError):
            facts["models"] = []
        if not facts["models"]:
            return Health("limited", "Running, but it reported no checkpoint models.", "Workflows may need other loaders.", facts)
        return Health("ready", f"Running at {self.url} with {len(facts['models'])} checkpoint models.", "", facts)

    def generate(self, *, request: dict, target: Path) -> dict:
        prompt_id = self._call("POST", "/prompt", json={"prompt": request}).json().get("prompt_id")
        if not prompt_id:
            raise StudioError("image_rejected", "ComfyUI did not accept the workflow.", status=502)
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            entry = self._call("GET", f"/history/{prompt_id}").json().get(prompt_id)
            if entry and (entry.get("outputs") or entry.get("status", {}).get("completed") is False):
                break
            time.sleep(1)
        else:
            raise StudioError("image_timeout", "ComfyUI took too long.", status=504)
        images = [i for node in entry.get("outputs", {}).values() for i in node.get("images", [])]
        if not images:
            raise StudioError("image_failed", "ComfyUI finished without an image.", status=502, details=str(entry.get("status"))[:2000])
        first = images[0]
        params = {k: first.get(k, "") for k in ("filename", "subfolder", "type")}
        target.write_bytes(self._call("GET", "/view", timeout=120, params=params).content)
        return {"images_available": len(images), "prompt_id": prompt_id}

    def guide(self, health: Health) -> str:
        if not health.usable:
            return ""
        models = ", ".join(health.facts.get("models", [])) or "unknown"
        return f"""Pictures can be generated with ComfyUI on this computer. Checkpoint models: {models}
  studio image generate --workflow work/workflows/scene_004.json --out assets/images/scene_004_v1.png
The workflow file is ComfyUI's API format: {{"1": {{"class_type": "...", "inputs": {{...}}}}, ...}} and ends in a SaveImage node."""
