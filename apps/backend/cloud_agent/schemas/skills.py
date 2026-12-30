"""The content of a skill, and what its owner and a turn read of it."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 - Pydantic model field.
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent.domain.skills import (
    MAX_SKILL_BYTES,
    MAX_SKILL_DESCRIPTION_LENGTH,
    MAX_SKILL_NAME_LENGTH,
    skill_size_label,
)
from cloud_agent.settings import skill_max_bytes, skill_max_selected, skill_max_selection_bytes


class SkillLimits(BaseModel):
    """The server's selection and editor bounds."""

    max_selected: int = Field(default_factory=lambda: skill_max_selected())
    max_selection_bytes: int = Field(default_factory=lambda: skill_max_selection_bytes())
    max_skill_bytes: int = Field(default_factory=lambda: skill_max_bytes())
    max_name_length: int = MAX_SKILL_NAME_LENGTH
    max_description_length: int = MAX_SKILL_DESCRIPTION_LENGTH


class SkillContent(BaseModel):
    """The reusable instructions and when an agent should apply them."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=MAX_SKILL_NAME_LENGTH)
    description: str = Field(min_length=1, max_length=MAX_SKILL_DESCRIPTION_LENGTH)
    instructions: str = Field(min_length=1, max_length=MAX_SKILL_BYTES)

    @field_validator("name", "description", "instructions")
    @classmethod
    def text_only(cls, value: str) -> str:
        """Reject NUL and bound UTF-8 bytes, not just Python characters."""
        if "\x00" in value:
            raise ValueError("Skill text cannot contain NUL characters.")
        max_bytes = skill_max_bytes()
        if len(value.encode("utf-8")) > max_bytes:
            raise ValueError(f"A skill must be no larger than {skill_size_label(max_bytes)}.")
        return value


class SkillSummary(BaseModel):
    """One library entry without its potentially large instruction body."""

    id: int
    name: str
    description: str
    source: Literal["created", "uploaded", "github"]
    source_url: str | None = None
    source_revision: str | None = None
    default_enabled: bool = False
    revision: int
    content_revision: int = 1
    instruction_bytes: int = 0
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def instruction_size(cls, value: Any) -> Any:
        """Populate the size on full-row writes as well as SQL-projected summaries."""
        if isinstance(value, dict) and "instructions" in value:
            return {**value, "instruction_bytes": len(value["instructions"].encode("utf-8"))}
        return value


class SkillView(SkillSummary):
    """The full skill its owner can inspect."""

    instructions: str


class SelectedSkill(BaseModel):
    """The identity and revision selected for one immutable turn."""

    id: int
    name: str
    description: str
    revision: int


class SkillSnapshot(SelectedSkill):
    """The exact selected content, retained even after library deletion."""

    instructions: str
