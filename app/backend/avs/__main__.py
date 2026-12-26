"""python -m avs: run the server until Ctrl+C."""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
from datetime import UTC, datetime

import uvicorn
from pydantic import ValidationError

from .app import create_app
from .config import Env
from .security import redact
from .studio import Studio


class JsonLines(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"at": datetime.now(UTC).isoformat(), "level": record.levelname, "logger": record.name, "message": redact(record.getMessage())}
        for name in ("category", "project_id", "task_id"):
            if (value := getattr(record, name, None)) is not None:
                entry[name] = value
        if record.exc_info:
            entry["error"] = redact(self.formatException(record.exc_info))
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(env: Env, studio: Studio) -> None:
    file = logging.handlers.RotatingFileHandler(studio.layout.task_data / "server.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    file.setFormatter(JsonLines())
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    logging.basicConfig(level=env.log_level.upper(), handlers=[file, console], force=True)
    for noisy in ("httpx", "httpcore", "watchfiles", "alembic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main() -> int:
    try:
        env = Env()
    except ValidationError as error:
        for problem in error.errors():
            print(f"Configuration problem: {'.'.join(map(str, problem['loc']))} {problem['msg']}", file=sys.stderr)
        return 1
    studio = Studio(env)
    configure_logging(env, studio)
    address = f"http://{'127.0.0.1' if env.host in ('0.0.0.0', '::') else env.host}:{env.port}"
    print(f"\n  AI Video Studio   {address}\n", flush=True)
    if env.require_login:
        print(f"  First visit in a browser:  {address}/open?key={studio.key}\n", flush=True)
    config = uvicorn.Config(create_app(env, studio), host=env.host, port=env.port, log_config=None, access_log=False, server_header=False,
                            timeout_graceful_shutdown=5)  # fmt: skip
    uvicorn.Server(config).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
