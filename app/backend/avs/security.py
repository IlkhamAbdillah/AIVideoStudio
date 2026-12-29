"""Local access protection.

Listening on 127.0.0.1 is not enough: any web page can send requests to
localhost, and so can the sandboxed Claude process. Therefore every API request
needs the access key (Bearer) or the cookie obtained with it. The key file is
outside the sandbox, so a task can never approve its own requests.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import Env, is_loopback

COOKIE = "avs_session"
SAFE = {"GET", "HEAD", "OPTIONS"}
PUBLIC = {"/api/health", "/api/auth/login", "/api/auth/session"}
MAX_BODY = 2 * 1024 * 1024
MAX_UPLOAD = 2 * 1024 * 1024 * 1024
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; connect-src 'self'; font-src 'self' data:; frame-src 'self'; "
    "frame-ancestors 'self'; base-uri 'none'; form-action 'self'; object-src 'none'"
)

_SECRETS = re.compile(
    r"sk-ant-[A-Za-z0-9_\-]{8,}|[se]k-fish-[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|avs_[A-Za-z0-9_\-]{20,}"
    r"|(?i:bearer\s+)[A-Za-z0-9._\-]{16,}"
)
_ASSIGNED = re.compile(r"(?i)\b([A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*\s*[=:]\s*[\"']?)([^\s\"',;]{6,})")


_known: set[str] = set()


def never_show(secret: str) -> None:
    """For keys that cannot be recognised by their form."""
    if len(secret) >= 16:
        _known.add(secret)


def redact(text: str) -> str:
    """Remove anything that looks like a credential before it is logged or shown."""
    for secret in tuple(_known):
        text = text.replace(secret, "[hidden]")
    return _ASSIGNED.sub(r"\1[hidden]", _SECRETS.sub("[hidden]", text))


def load_key(folder: Path) -> str:
    path = folder / "access_key"
    if path.is_file() and len(key := path.read_text("ascii").strip()) >= 32:
        return key
    path.unlink(missing_ok=True)
    key = "avs_" + secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(key)
    return key


class Guard:
    def __init__(self, app: ASGIApp, env: Env, key: str) -> None:
        self.app, self.env, self.key = app, env, key
        self.session = hmac.new(key.encode(), b"browser-session", hashlib.sha256).hexdigest()
        self.hosts = {h.strip().lower() for h in env.allowed_hosts.split(",") if h.strip()}
        self.dev = {o.strip() for o in env.dev_origins.split(",") if o.strip()}

    def key_matches(self, value: str) -> bool:
        return secrets.compare_digest(value.encode(), self.key.encode())

    def signed_in(self, request: Request) -> bool:
        if not self.env.require_login:
            return True
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            return self.key_matches(header[7:].strip())
        return secrets.compare_digest(request.cookies.get(COOKIE, "").encode(), self.session.encode())

    def _refusal(self, request: Request) -> tuple[int, str, str] | None:
        host = request.headers.get("host", "")
        name = re.sub(r":\d+$", "", host).lower()
        if not is_loopback(name) and name not in self.hosts:
            return 421, "invalid_host", "AI Video Studio only answers on its own local address."
        path = request.url.path
        if not path.startswith("/api/"):
            return None
        if path.startswith("/api/agent/"):
            return None  # those routes check the token of the running task
        if request.method not in SAFE and "authorization" not in request.headers:
            # A browser always sends Origin with these methods. It must be this very page.
            origin = request.headers.get("origin", "")
            if origin not in {f"http://{host}", f"https://{host}"} | self.dev:
                return 403, "wrong_origin", "This request did not come from the AI Video Studio page."
        if path not in PUBLIC and not self.signed_in(request):
            return 401, "login_required", "Sign in with the access key to continue."
        upload = request.method == "PUT" and path.endswith("/files")
        length = request.headers.get("content-length", "0")
        if request.method not in SAFE and int(length if length.isdigit() else 0) > (MAX_UPLOAD if upload else MAX_BODY):
            return 413, "too_large", "The request is too large."
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        api = scope["path"].startswith("/api/")

        async def guarded(message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
                if "content-security-policy" not in headers and not scope["path"].startswith("/api/docs"):
                    headers["Content-Security-Policy"] = CSP
                if api and "cache-control" not in headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        if refusal := self._refusal(request):
            status, code, message = refusal
            return await JSONResponse({"error": {"code": code, "message": message}}, status)(scope, receive, guarded)
        await self.app(scope, receive, guarded)
