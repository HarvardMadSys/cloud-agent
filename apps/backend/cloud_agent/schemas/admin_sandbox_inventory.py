"""Bounded metadata-only inventory synchronization contracts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.cursors import DatabaseSnapshot, cursor_scope
from cloud_agent.schemas.admin_sandboxes import AdminSandbox


def inventory_scope(state: str, include_archived: bool, limit: int) -> str:
    """Bind a snapshot and its change feed to the same visibility and page size."""
    return cursor_scope(["sandbox-inventory", state, str(include_archived), str(limit)])


class SandboxInventoryCursor(BaseModel):
    """An immutable snapshot page, or changes since one PostgreSQL snapshot."""

    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    scope: str
    snapshot_id: str | None = Field(default=None, max_length=64)
    page: int = Field(default=0, ge=0, le=2147483646)
    database_snapshot: DatabaseSnapshot | None = None
    target_snapshot: DatabaseSnapshot | None = None
    after_kind: Literal["sandbox", "host"] | None = None
    after_id: str | None = Field(default=None, max_length=256)


class AdminSandboxHostObservation(BaseModel):
    """One host heartbeat change, shared by all its sandbox rows."""

    host: str
    last_heartbeat_at: datetime | None = None


class AdminSandboxInventoryPage(BaseModel):
    """A snapshot page or bounded upserts/removals; counts belong to snapshots."""

    sandboxes: list[AdminSandbox] = Field(default_factory=list)
    mode: Literal["snapshot", "delta"] = "snapshot"
    deleted_ids: list[str] = Field(default_factory=list)
    hosts: list[AdminSandboxHostObservation] = Field(default_factory=list)
    total_count: int | None = None
    observed_at: datetime
    next_cursor: str | None = None
    change_cursor: str | None = None
    reset_required: bool = False
