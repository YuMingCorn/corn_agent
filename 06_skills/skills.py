"""Skills: instructions that the agent loads only when a task needs them.

A skill is a folder under skills/ with a SKILL.md file:

    skills/explain-code/SKILL.md
    ---
    name: explain-code
    description: What the skill does, and when to use it.
    ---
    The steps the model should follow (the body).

The agent sees a skill in three levels, so unused skills cost almost nothing:

1. Catalog: the name and description of every skill go into the system prompt.
2. Body: the model calls the load_skill tool, and the SKILL.md body comes back as a tool result.
3. Files: other files in the skill folder (such as a template) are read with read_file,
   only when the body says so.

This file only reads skills. It never runs anything that a skill says.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from utils import get_logger

logger = get_logger("SKILLS")

SKILLS_ROOT = Path(__file__).resolve().parent / "skills"
SKILL_FILE = "SKILL.md"
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_NAME = 64
MAX_DESCRIPTION = 1024
# A body longer than this is rejected. tools.MAX_OUTPUT (8000) would cut it off silently.
MAX_BODY = 6000


class SkillError(ValueError):
    """A skill folder that cannot be used."""


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    folder: Path

    def files(self) -> list[str]:
        """Other files in the skill folder, as paths relative to the workspace."""
        workspace = self.folder.parent.parent
        return sorted(
            p.relative_to(workspace).as_posix()
            for p in self.folder.rglob("*")
            if p.is_file() and p.name != SKILL_FILE
        )


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_skill_text(text: str) -> tuple[dict[str, str], str]:
    """Split SKILL.md into its frontmatter fields and its body.

    The frontmatter is the part between the first two "---" lines. Each line is
    "key: value". This is a small subset of YAML, so no YAML package is needed.
    """
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillError("SKILL.md must start with a '---' line")
    try:
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        raise SkillError("the frontmatter has no closing '---' line") from None

    fields: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise SkillError(f"frontmatter line is not 'key: value': {line!r}")
        fields[key.strip()] = value.strip().strip("'\"")
    body = "\n".join(lines[end + 1 :]).strip()
    return fields, body


def load_skill_folder(folder: Path) -> Skill:
    """Read and check one skill folder. Raise SkillError if it cannot be used."""
    path = folder / SKILL_FILE
    if not path.is_file():
        raise SkillError(f"{SKILL_FILE} not found")
    fields, body = parse_skill_text(path.read_text(encoding="utf-8"))

    name = fields.get("name", "")
    description = fields.get("description", "")
    if not NAME_RE.match(name) or len(name) > MAX_NAME:
        raise SkillError(
            f"name must be lowercase letters, digits and hyphens: {name!r}"
        )
    if name != folder.name:
        raise SkillError(f"name {name!r} does not match the folder name")
    if not description:
        raise SkillError("description is missing")
    if len(description) > MAX_DESCRIPTION:
        raise SkillError(f"description is longer than {MAX_DESCRIPTION} characters")
    if not body:
        raise SkillError("the body is empty")
    if len(body) > MAX_BODY:
        raise SkillError(f"the body is longer than {MAX_BODY} characters")
    return Skill(name, description, body, folder)


def discover(root: Path = SKILLS_ROOT) -> dict[str, Skill]:
    """Find every usable skill under root. A bad skill is skipped with a warning,
    so one broken folder does not stop the agent."""
    skills: dict[str, Skill] = {}
    if not root.is_dir():
        return skills
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        try:
            skill = load_skill_folder(folder)
        except (SkillError, OSError, UnicodeDecodeError) as e:
            logger.warning(f"Skipped skill folder {folder.name}: {e}")
            continue
        skills[skill.name] = skill
    return skills


# ---------------------------------------------------------------------------
# What the model sees
# ---------------------------------------------------------------------------


def catalog(skills: dict[str, Skill]) -> str:
    """Level 1: one line per skill, for the system prompt."""
    if not skills:
        return ""
    lines = [f"- {s.name}: {s.description}" for s in skills.values()]
    return (
        "Available skills:\n"
        + "\n".join(lines)
        + "\nWhen a task matches a skill, call load_skill with its name first, "
        "then follow its steps. Load a skill only when you need it."
    )


def render_skill(skill: Skill) -> str:
    """Level 2: the body, and the list of level 3 files the body may refer to."""
    text = f'<skill name="{skill.name}">\n{skill.body}\n</skill>'
    files = skill.files()
    if files:
        text += (
            "\nFiles in this skill (read them with read_file when the steps say so):\n"
        )
        text += "\n".join(f"- {f}" for f in files)
    return text
