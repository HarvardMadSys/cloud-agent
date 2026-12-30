"""The bounds of a skill and of a selection of skills, and what a wrong one is refused with."""

from __future__ import annotations

from cloud_agent.domain.errors import Refused
from cloud_agent.settings import integer_setting

MAX_SKILL_BYTES = 64 * 1024
MAX_SKILL_NAME_LENGTH = 80
MAX_SKILL_DESCRIPTION_LENGTH = 1024


def skill_max_bytes() -> int:
    """Read the active editor/import byte limit within the fixed schema cap."""
    return integer_setting("skills.max_skill_bytes")


def skill_max_selection_bytes() -> int:
    """Read the combined instruction quota for one turn and account defaults."""
    return integer_setting("skills.max_selection_bytes")


def skill_max_selected() -> int:
    """Read how many skills one turn may select."""
    return integer_setting("skills.max_selected")


def skill_max_library() -> int:
    """Read the quota for live entries in an owner's library."""
    return integer_setting("skills.max_library")


def skill_size_label(size: int) -> str:
    """Describe a configured instruction quota, including sub-kilobyte values."""
    return f"{size / 1024:g} KB" if size >= 1024 else f"{size} bytes"


class SkillError(Refused):
    """An invalid skill, selection, or import the owner can correct."""

    def __init__(self, message: str) -> None:
        super().__init__("invalid", "invalid_skill", message)


class SkillConflict(Refused):
    """A duplicate name or a write made against an older revision."""

    def __init__(self, message: str) -> None:
        super().__init__("conflict", "skill_conflict", message)
