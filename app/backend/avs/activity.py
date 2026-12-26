"""Activity log: one row in the database, one line in the log, one event for open pages."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from .models import ActivityLog
from .security import redact

log = logging.getLogger("avs.activity")


def record(session: Session, category: str, message: str, *, level: str = "info", project_id=None, task_id=None, **data) -> None:
    message = redact(message)
    session.add(ActivityLog(category=category, message=message, level=level, project_id=project_id, task_id=task_id, data=data or None))
    log.log(
        {"error": logging.ERROR, "warning": logging.WARNING}.get(level, logging.INFO),
        message,
        extra={"category": category, "project_id": project_id, "task_id": task_id},
    )
