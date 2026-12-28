"""Rule files, their history, and their order of precedence.

The files on disk are what Claude is given. Each saved state is also kept as a
RuleVersion, including edits made outside the app, so nothing is ever lost.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .activity import record
from .config import Layout
from .errors import conflict, invalid, not_found
from .models import Project, RuleSet, RuleVersion
from .paths import project_root, write_atomic
from .templates import GLOBAL_TEMPLATES, PROJECT_TEMPLATES

MAX_BYTES = 64 * 1024
LEVELS = {1: "Global Rules", 2: "Project Rules", 3: "Scene Instructions"}


@dataclass(frozen=True)
class RuleFile:
    name: str
    path: str
    title: str
    level: int
    purpose: str


GLOBAL_FILES = (
    RuleFile("GLOBAL_RULES.md", "GLOBAL_RULES.md", "Global rules", 1, "Applies to every project, above everything else."),
    RuleFile("VISUAL_GUIDELINES.md", "VISUAL_GUIDELINES.md", "Visual guidelines", 1, "Look, colour, light and text on screen."),
    RuleFile("AUDIO_GUIDELINES.md", "AUDIO_GUIDELINES.md", "Audio guidelines", 1, "Narration, music, effects and loudness."),
    RuleFile("PRODUCTION_GUIDELINES.md", "PRODUCTION_GUIDELINES.md", "Production guidelines", 1, "How the work is done and checked."),
    RuleFile("CHARACTER_CONSISTENCY.md", "CHARACTER_CONSISTENCY.md", "Character consistency", 1, "What must never change about a character."),
    RuleFile("VIDEO_FORMAT_GUIDELINES.md", "VIDEO_FORMAT_GUIDELINES.md", "Video formats", 1, "Landscape and portrait composition, and encoding."),
)  # fmt: skip
PROJECT_FILES = (
    RuleFile("PROJECT_RULES.md", "PROJECT_RULES.md", "Project rules", 2, "Rules for this project only."),
    RuleFile("CHARACTERS.md", "references/characters/CHARACTERS.md", "Characters", 2, "Identity, appearance and clothing."),
    RuleFile("ENVIRONMENTS.md", "references/environments/ENVIRONMENTS.md", "Environments", 2, "Places and what identifies them."),
    RuleFile("VISUAL_STYLE.md", "references/visual_style/VISUAL_STYLE.md", "Visual style", 2, "Palette, lighting, typography and motion."),
    RuleFile("NARRATIVE.md", "references/NARRATIVE.md", "Narrative", 2, "Story, tone, audience and narration."),
    RuleFile("SCENE_INSTRUCTIONS.md", "SCENE_INSTRUCTIONS.md", "Scene instructions", 3, "Directions for individual scenes. Lowest priority."),
)  # fmt: skip


def definitions(project: Project | None) -> tuple[RuleFile, ...]:
    return PROJECT_FILES if project else GLOBAL_FILES


def root_of(layout: Layout, project: Project | None) -> Path:
    return project_root(layout, project) if project else layout.global_rules


def _digest(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def ensure(session: Session, layout: Layout, project: Project | None) -> None:
    """Create missing rule files from the templates and record outside edits as new versions."""
    templates = PROJECT_TEMPLATES if project else GLOBAL_TEMPLATES
    root = root_of(layout, project)
    for item in definitions(project):
        rule_set = _find(session, project, item.name)
        if rule_set is None:
            rule_set = RuleSet(project_id=project.id if project else None, name=item.name, path=item.path)
            session.add(rule_set)
            session.flush()
        path = root / item.path
        latest = rule_set.versions[-1] if rule_set.versions else None
        if not path.exists():
            # A deleted rule file is restored rather than silently dropping its rules.
            content = latest.content if latest else templates[item.name]
            write_atomic(path, content)
            if latest:
                record(session, "rule", f"{item.name} was missing and has been restored.", level="warning",
                       project_id=rule_set.project_id)  # fmt: skip
        else:
            content = path.read_text("utf-8", errors="replace")
        if latest is None or latest.sha256 != _digest(content):
            _add_version(session, rule_set, content, "disk" if latest else "template", "")
            if latest:
                record(session, "rule", f"{item.name} was changed outside the app. The previous version is kept.",
                       project_id=rule_set.project_id)  # fmt: skip


def _find(session: Session, project: Project | None, name: str) -> RuleSet | None:
    owner = RuleSet.project_id == project.id if project else RuleSet.project_id.is_(None)
    return session.scalar(select(RuleSet).where(owner, RuleSet.name == name))


def _add_version(session: Session, rule_set: RuleSet, content: str, source: str, note: str) -> RuleVersion:
    number = rule_set.versions[-1].number + 1 if rule_set.versions else 1
    version = RuleVersion(number=number, content=content, sha256=_digest(content), source=source, note=note[:300])
    rule_set.versions.append(version)
    session.flush()
    return version


def save(session: Session, layout: Layout, project: Project | None, name: str, content: str, base: int | None, note="") -> None:
    item = next((d for d in definitions(project) if d.name == name), None)
    if item is None:
        raise not_found("That rule file")
    content = content.replace("\r\n", "\n")
    if len(content.encode()) > MAX_BYTES:
        raise invalid("A rule file can be at most 64 KB.", "Move long reference material to the references folder.")
    ensure(session, layout, project)
    rule_set = _find(session, project, name)
    latest = rule_set.versions[-1]
    if base is not None and base != latest.number:
        raise conflict(
            f"{name} changed while you were editing it (now version {latest.number}).",
            "Copy your text, reload the page and apply it again.",
            "rule_changed",
        )
    if latest.sha256 == _digest(content):
        return
    version = _add_version(session, rule_set, content, "app", note)
    write_atomic(root_of(layout, project) / item.path, content)
    record(session, "rule", f"{name} saved as version {version.number}.", project_id=rule_set.project_id)


def add(session: Session, layout: Layout, project: Project | None, name: str, text: str, note="") -> None:
    """Puts `text` at the end of a rule file. Nothing changes if the file already contains it."""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise invalid("There is no text to add.")
    ensure(session, layout, project)
    rule_set = _find(session, project, name)
    if rule_set is None:
        raise not_found("That rule file")
    save(session, layout, project, name, _appended(project, name, rule_set.versions[-1].content, text), None, note)


def _appended(project: Project | None, name: str, content: str, text: str) -> str:
    if text in content:
        return content
    if project and content == PROJECT_TEMPLATES[name]:
        # Only the title: the rest told the user what to write here. The starting text of global files is real rules.
        content = content.split("\n", 1)[0]
    return f"{content.rstrip()}\n\n{text}\n".lstrip()


def apply(session: Session, layout: Layout, project: Project, changes: list[tuple[str, list[dict]]], note: str) -> dict[str, int]:
    """Saves proposed changes, each a rule file with exact replacements, all or none. Returns the new version of each file."""
    owners = {item.name: owner for owner in (None, project) for item in definitions(owner)}
    for owner in (None, project):
        ensure(session, layout, owner)
    texts: dict[str, str] = {}
    for file, edits in changes:
        name = Path(file.strip()).name
        if name not in owners:
            raise invalid(f"{file} is not a rule file.", "Change the rule yourself, then send an answer.")
        content = texts.get(name) or _find(session, owners[name], name).versions[-1].content
        for edit in edits:
            find, replace = (str(edit.get(key) or "").replace("\r\n", "\n") for key in ("find", "replace"))
            if not find.strip():
                content = _appended(owners[name], name, content, replace.strip()) if replace.strip() else content
            elif content.count(find) == 1:
                content = content.replace(find, replace)
            else:
                raise conflict(
                    f"{name} no longer has the text that would be replaced." if find not in content else f"The text to replace is not unique in {name}.",
                    "Nothing was changed. Edit the rule yourself, then send an answer.", "rule_changed",
                )  # fmt: skip
        texts[name] = content
    for name, content in texts.items():
        save(session, layout, owners[name], name, content, None, note)
    return {name: _find(session, owners[name], name).versions[-1].number for name in texts}


def problems(content: str, template: str) -> tuple[str, str]:
    """A factual status for one rule file. Whether Claude followed it is reported per task."""
    if not content.strip():
        return "empty", "The file is empty, so it adds no rules."
    if content == template:
        return "template", "Still the starting text. Edit it to fit your work."
    if len(content.encode()) > MAX_BYTES:
        return "too_large", "Larger than 64 KB. Shorten it before the next task."
    return "ready", "Included in every task."


def view(session: Session, layout: Layout, project: Project | None) -> list[dict]:
    templates = PROJECT_TEMPLATES if project else GLOBAL_TEMPLATES
    out = []
    for item in definitions(project):
        rule_set = _find(session, project, item.name)
        if rule_set is None:
            continue
        latest = rule_set.versions[-1]
        status, detail = problems(latest.content, templates[item.name])
        out.append(
            {
                "name": item.name,
                "path": item.path,
                "title": item.title,
                "purpose": item.purpose,
                "level": item.level,
                "level_name": LEVELS[item.level],
                "content": latest.content,
                "version": latest.number,
                "updated_at": latest.created_at,
                "status": status,
                "status_detail": detail,
                "versions": [{"number": v.number, "source": v.source, "note": v.note, "created_at": v.created_at} for v in reversed(rule_set.versions)],
            }
        )
    return out


def version_text(session: Session, project: Project | None, name: str, number: int) -> str:
    rule_set = _find(session, project, name)
    version = next((v for v in rule_set.versions if v.number == number), None) if rule_set else None
    if version is None:
        raise not_found("That version")
    return version.content


def naming(session: Session, reference: str) -> list[str]:
    """The current rule files that name an entry of the global library, or something inside it."""
    pattern = re.compile(re.escape(reference) + r"(?![\w-]|\.\w)")
    found = []
    for rule_set in session.scalars(select(RuleSet).order_by(RuleSet.project_id, RuleSet.name)):
        project = session.get(Project, rule_set.project_id) if rule_set.project_id else None
        if project and project.deleted_at:
            continue
        if rule_set.versions and pattern.search(rule_set.versions[-1].content):
            found.append(f"{rule_set.name} ({project.name if project else 'global'})")
    return found


def for_task(session: Session, layout: Layout, project: Project | None) -> list[tuple[RuleFile, RuleVersion]]:
    """Current rules, highest priority first. Without a project, the global ones."""
    found = []
    for owner in (None, project) if project else (None,):
        ensure(session, layout, owner)
        for item in definitions(owner):
            latest = _find(session, owner, item.name).versions[-1]
            if len(latest.content.encode()) > MAX_BYTES:
                raise invalid(f"{item.name} is larger than 64 KB.", "Shorten it, then retry.", "rules_too_large")
            found.append((item, latest))
    return sorted(found, key=lambda pair: pair[0].level)
