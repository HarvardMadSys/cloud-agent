"""Opaque cursors for the owner notification-state change feed."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent.domain.cursors import DatabaseSnapshot, cursor_scope


def notification_scope(user_id: str, limit: int) -> str:
    """Bind a cursor to one owner and page size; never use it as authority."""
    return cursor_scope(["notification-state", user_id, limit])


class NotificationStateCursor(BaseModel):
    """An active-job bootstrap page or changes since one PostgreSQL snapshot."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[2] = 2
    scope: str
    database_snapshot: DatabaseSnapshot
    bootstrap: bool = False
    bootstrap_at: datetime | None = None
    bootstrap_phase: Literal["active", "recent"] | None = None
    after_changed_at: datetime | None = None
    target_snapshot: DatabaseSnapshot | None = None
    after_kind: Literal["job", "thread"] | None = None
    after_xid: int | None = Field(default=None, ge=1, lt=2**64, strict=True)
    after_id: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("after_id")
    @classmethod
    def valid_after_id(cls, value: str | None) -> str | None:
        """Keep database text binds valid even for a forged cursor."""
        if value is not None and (
            "\x00" in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value)
        ):
            raise ValueError("Invalid cursor identity.")
        return value

    @model_validator(mode="after")
    def valid_page_shape(self) -> Self:
        """Keep forged cursors from widening or ambiguously skipping a page."""
        if self.bootstrap:
            if self.bootstrap_at is None or self.target_snapshot is not None:
                raise ValueError("Invalid bootstrap cursor.")
            if self.after_kind is not None or self.after_xid is not None:
                raise ValueError("Invalid bootstrap position.")
            phase = self.bootstrap_phase or "active"
            if phase == "active" and self.after_changed_at is not None:
                raise ValueError("Invalid bootstrap position.")
            if phase == "recent" and ((self.after_changed_at is None) != (self.after_id is None)):
                raise ValueError("Invalid bootstrap position.")
        elif (
            self.bootstrap_at is not None
            or self.bootstrap_phase is not None
            or self.after_changed_at is not None
        ):
            raise ValueError("Invalid change cursor.")
        elif self.target_snapshot is None:
            if (
                self.after_kind is not None
                or self.after_xid is not None
                or self.after_id is not None
            ):
                raise ValueError("Invalid change position.")
        elif self.after_kind is None or self.after_id is None or self.after_xid is None:
            raise ValueError("Invalid change position.")
        if self.bootstrap_at is not None and self.bootstrap_at.tzinfo is None:
            raise ValueError("Invalid bootstrap time.")
        if self.after_changed_at is not None and self.after_changed_at.tzinfo is None:
            raise ValueError("Invalid bootstrap time.")
        return self
