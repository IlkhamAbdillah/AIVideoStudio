"""Older databases hold each answer to a question as a task (and a revision) of its own. Today the task that asked goes on.

Here such a chain is found, so that the app shows and treats it as the one task it would be today. The first task gives the
number and the instruction, the newest one the state. Nothing in the database is changed. A new task is a chain of one.
"""

from __future__ import annotations

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, aliased

from .models import Revision, Task

_other = aliased(Task)
IS_ANSWERED = (Task.status == "needs_input") & exists().where(_other.parent_task_id == Task.id)
IS_ANSWER = exists().where(_other.id == Task.parent_task_id, _other.status == "needs_input")


def newest(session: Session, task: Task) -> Task:
    while task.status == "needs_input" and (later := session.scalar(select(Task).where(Task.parent_task_id == task.id).order_by(Task.id.desc()).limit(1))):
        task = later
    return task


def of(session: Session, task: Task) -> list[Task]:
    """From the first task to the newest."""
    chain = [newest(session, task)]
    while (parent := chain[0].parent_task_id and session.get(Task, chain[0].parent_task_id)) and parent.status == "needs_input":
        chain.insert(0, parent)
    return chain


def number(session: Session, task_id: int | None) -> int | None:
    """The task number that the user knows."""
    task = session.get(Task, task_id) if task_id else None
    return of(session, task)[0].id if task else None


def answers(chain: list[Task]) -> list[dict]:
    found, before = [], 0
    for n, task in enumerate(chain):
        if n:
            asked = {k: (chain[n - 1].result or {}).get(k) for k in ("outcome", "summary", "questions", "rule_conflicts")}
            found.append({"message": task.instruction, "at": task.created_at, "attempt": before, "asked": asked})
        found += [{"message": a["message"], "at": a["at"], "attempt": before + a["attempt"], "asked": a["asked"]} for a in task.answers or []]
        before += task.attempts
    return found


def locate_attempt(chain: list[Task], attempt: int) -> tuple[Task, int]:
    """Attempts are counted through the chain: the task that made this one, and its number there."""
    for task in chain[:-1]:
        if attempt <= task.attempts:
            return task, attempt
        attempt -= task.attempts
    return chain[-1], attempt


def merge_changes(parts: list[list[dict]]) -> list[dict]:
    """A file that was created first and changed later is a new file."""
    files: dict[str, dict] = {}
    for change in (c for part in parts for c in part):
        created = files.get(change["path"], {}).get("change") == "created" and change["change"] == "modified"
        files[change["path"]] = {**change, "change": "created"} if created else change
    return list(files.values())


def revision_number(session: Session, revision: Revision) -> int:
    """Counted without the answers that were revisions. `Revision.number` stays as it is, because it names the file on the disk."""
    earlier = select(func.count()).select_from(Revision).join(Task, Task.id == Revision.task_id)
    return session.scalar(earlier.where(Revision.project_id == revision.project_id, Revision.number <= revision.number, ~IS_ANSWER))
