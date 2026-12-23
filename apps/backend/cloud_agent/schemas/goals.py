"""Conversation goal writes and revision-aware responses."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.goals.models import MAX_OBJECTIVE_CHARS, GoalView
from cloud_agent_shared.storable_fields import DbInteger


class GoalInput(BaseModel):
    """An owner's completion condition for one conversation.

    ``max_rounds`` is **tri-state**: omitted leaves the goal's bound alone, a number
    sets one and an explicit ``null`` lifts it, so writers read :attr:`states_max_rounds`.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    objective: str = Field(min_length=1, max_length=MAX_OBJECTIVE_CHARS)
    max_rounds: DbInteger | None = Field(
        None,
        ge=1,
        description="A number bounds the automatic rounds, null lifts the bound, omitted keeps it.",
    )

    @property
    def states_max_rounds(self) -> bool:
        """Whether the request set the field: omitted and null both validate as ``None``."""
        return "max_rounds" in self.model_fields_set


class GoalRequest(BaseModel):
    """A goal write; omitting ``revision`` overwrites whatever is there."""

    goal: GoalInput
    revision: DbInteger | None = Field(None, ge=0)


class GoalRevisionRequest(BaseModel):
    """An optional compare-and-set guard on a goal operation; omitted acts on the current goal."""

    revision: DbInteger | None = Field(None, ge=0)


class GoalResponse(BaseModel):
    """The conversation's goal after a write; ``revision`` is there even without a goal."""

    thread_id: str
    goal: GoalView | None = None
    revision: int


class GoalClearedResponse(BaseModel):
    """The conversation after removing its goal."""

    thread_id: str
    cleared: bool = True
    revision: int
