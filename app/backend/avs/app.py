"""Creates the web application: API, live events and the built dashboard."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import ValidationError

from . import __version__, agent_api, api
from .config import Env
from .errors import StudioError
from .paths import inside
from .security import COOKIE, Guard
from .studio import Studio

log = logging.getLogger("avs.http")


def create_app(env: Env | None = None, studio: Studio | None = None) -> FastAPI:
    env = env or Env()
    studio = studio or Studio(env)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        studio.start()
        yield
        studio.stop()

    app = FastAPI(
        title="AI Video Studio", version=__version__, lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None,
        description="Local API of AI Video Studio. Send `Authorization: Bearer <key>` with the key from config/access_key.",
    )  # fmt: skip
    app.state.studio = studio
    app.state.guard = Guard(app, env, studio.key)  # for its helpers; the middleware below does the checking
    app.add_middleware(Guard, env=env, key=studio.key)
    app.include_router(api.router)
    app.include_router(agent_api.router)

    @app.exception_handler(StudioError)
    async def _studio_error(_: Request, error: StudioError):
        return JSONResponse(error.body(), error.status)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, error: RequestValidationError):
        return _validation(error.errors())

    @app.exception_handler(ValidationError)
    async def _invalid_model(_: Request, error: ValidationError):
        return _validation(error.errors())

    def _validation(errors) -> JSONResponse:
        problems = [{"field": ".".join(str(p) for p in e["loc"] if p != "body"), "problem": e["msg"].removeprefix("Value error, ")} for e in errors]
        first = problems[0]
        text = f"{first['field']}: {first['problem']}" if first["field"] else first["problem"]
        return JSONResponse({"error": {"code": "invalid_request", "message": text, "details": problems}}, 422)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, error: Exception):
        log.exception("unhandled error at %s", request.url.path, exc_info=error)
        return JSONResponse({"error": {"code": "internal_error", "message": "Something went wrong in the server.", "hint": "See the server log."}}, 500)

    @app.get("/open", include_in_schema=False)
    def open_with_key(key: str, request: Request):
        """The link printed at start: exchanges the key for a cookie and removes it from the address bar."""
        response = RedirectResponse("/", status_code=303)
        if app.state.guard.key_matches(key):
            response.set_cookie(COOKIE, app.state.guard.session, max_age=30 * 86400, httponly=True, samesite="strict", path="/")
        return response

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def dashboard(path: str):
        if path.startswith("api/"):
            return JSONResponse({"error": {"code": "not_found", "message": "There is no such address."}}, 404)
        root = env.frontend_dir
        if not (root / "index.html").is_file():
            return JSONResponse({"error": {"code": "dashboard_missing", "message": "The dashboard is not built.", "hint": "Run python3 start.py"}}, 503)
        name = path.strip("/") or "index"
        for candidate in (name, f"{name}.html", f"{name}/index.html"):
            file = inside(root, candidate)
            if file.is_file():
                fixed = "/_next/static/" in f"/{candidate}"
                return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable" if fixed else "no-cache"})
        return (
            FileResponse(root / "404.html", status_code=404)
            if (root / "404.html").is_file()
            else JSONResponse({"error": {"code": "not_found", "message": "Not found."}}, 404)
        )

    return app
