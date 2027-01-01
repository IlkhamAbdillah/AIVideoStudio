"""Plans: a new production starts with a task that only plans. Each step of the plan is then a task of its own, started by
the user one at a time or up to a chosen step.

Only the next step is ever queued. It is created in the write that completes the one before, so a step that fails, needs a
decision or is cancelled holds back the rest without further bookkeeping.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import chains
from .errors import conflict, invalid
from .models import Task

DONE = "completed"


def steps(plan: Task) -> list[dict]:
    return (plan.result or {}).get("plan") or []


def task_of(session: Session, plan: Task, number: int) -> Task | None:
    """The newest task for a step. In older projects, an answer to a step was a new task."""
    return session.scalar(select(Task).where(Task.plan_task_id == plan.id, Task.plan_step == number).order_by(Task.id.desc()).limit(1))


def replaced_by(session: Session, plan: Task) -> int | None:
    return session.scalar(select(Task.id).where(Task.parent_task_id == plan.id, Task.planning.is_(True)).order_by(Task.id.desc()).limit(1))


def next_step(session: Session, plan: Task) -> int | None:
    """The first step that is not completed."""
    for number in range(1, len(steps(plan)) + 1):
        task = task_of(session, plan, number)
        if task is None or task.status != DONE:
            return number
    return None


def open_plan(session: Session, project_id: int) -> Task | None:
    """The newest plan of a project, while steps are left and the user has not closed it."""
    plan = session.scalar(select(Task).where(Task.project_id == project_id, Task.planning.is_(True)).order_by(Task.id.desc()).limit(1))
    if plan is None or plan.plan_closed_at or plan.status not in ("planned", DONE) or next_step(session, plan) is None:
        return None
    return plan


def stopped(session: Session, plan: Task) -> bool:
    """The user cancelled a step or stopped the series. A series that only reached the chosen step keeps `plan_until`."""
    return plan.plan_until is None and task_of(session, plan, 1) is not None


def require_unfinished(session: Session, plan: Task) -> None:
    if not plan.planning or plan.status not in ("planned", DONE) or not steps(plan):
        raise conflict("This task has no finished plan.")
    if newer := replaced_by(session, plan):
        raise conflict(f"This plan was replaced by the one in task {newer}.")
    if next_step(session, plan) is None:
        raise conflict("All steps of this plan are done.")


def require_startable(session: Session, plan: Task, until: int) -> int:
    """The number of the step to start. Raises when the plan cannot go on."""
    if not plan.planning or plan.status not in ("planned", DONE) or not steps(plan):
        raise conflict("This task has no finished plan.")
    if newer := replaced_by(session, plan):
        raise conflict(f"This plan was replaced by the one in task {newer}.", "Start the steps there.")
    number = next_step(session, plan)
    if number is None:
        raise conflict("All steps of this plan are done.")
    if not number <= until <= len(steps(plan)):
        raise invalid(f"Choose a step from {number} to {len(steps(plan))}.")
    return number


def step_task(session: Session, plan: Task, number: int) -> Task:
    """A new task for a step. It continues the Claude session of the step before, or of the plan."""
    step = steps(plan)[number - 1]
    before = task_of(session, plan, number - 1) if number > 1 else plan
    session_id = before.session_id if before else None
    return Task(
        project_id=plan.project_id, type=plan.type, target_format=plan.target_format, scope="project", scene_ref=plan.scene_ref,
        instruction=f"{step['title']}\n\n{step['work']}\n\nResult: {step['result']}", plan_task_id=plan.id, plan_step=number,
        session_id=session_id, next_mode="resume" if session_id else "fresh",
    )  # fmt: skip


def view(session: Session, plan: Task) -> dict | None:
    if not steps(plan):
        return None
    listed = []
    for number, step in enumerate(steps(plan), 1):
        task = task_of(session, plan, number)
        listed.append({**step, "number": number, "task_id": chains.number(session, task.id) if task else None, "status": task.status if task else None})
    return {
        "task_id": chains.number(session, plan.id), "until": plan.plan_until, "next": next_step(session, plan),
        "replaced_by": chains.number(session, replaced_by(session, plan)), "closed": plan.plan_closed_at is not None, "steps": listed,
    }  # fmt: skip


def original_request(session: Session, plan: Task) -> str:
    """What the user asked for, with the changes to the plan that came later."""
    said, task = [], plan
    while task:
        said += [a["message"].strip() for a in reversed(task.answers or [])]
        said.append(task.instruction.strip())
        task = session.get(Task, task.parent_task_id) if task.parent_task_id else None
    first, *changes = reversed(said)
    return "\n\n".join([first, *(f"Later the user added: {c}" for c in changes)])
