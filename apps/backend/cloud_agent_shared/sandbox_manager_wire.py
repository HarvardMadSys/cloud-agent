"""A retained group's identity and members, as the Sandbox Manager's callers send them.

A new member field also needs the SQL projections that read members, the worker
API's ``WorkerSandboxMember``, and the supervisor's ``SharedMemberManifest``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from cloud_agent_shared.host_settings import (
    DEFAULT_RESIDENT_SLOTS,
    DEFAULT_SANDBOX_CPU_LIMIT,
    DEFAULT_SANDBOX_DISK_MIB,
    DEFAULT_SANDBOX_MEMORY_LIMIT,
    DEFAULT_SANDBOX_STOP_TIMEOUT_S,
    MAX_RESIDENT_SLOTS,
    MAX_SANDBOX_DISK_MIB,
    MIN_RESIDENT_SLOTS,
)
from cloud_agent_shared.storable_fields import DbBigint, StorableName

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

ContextStatus = Literal["new", "live", "restored", "lost"]
ResidentState = Literal["stopped", "starting", "live", "restarting", "lost"]


class SharedMember(BaseModel):
    """Authoritative durable identity for one member alias."""

    thread_id: str = Field(..., min_length=1, max_length=256)
    native_session_id: str | None = Field(None, max_length=512)
    context_status: ContextStatus = "new"
    activation_generation: int = Field(0, ge=0)
    process_generation: int = Field(0, ge=0)
    residency_generation: int = Field(0, ge=0)
    resident_state: ResidentState = "stopped"
    resident_slot_id: int = Field(..., ge=0, le=127)
    last_settled_job_id: str | None = Field(None, max_length=256)


MEMBER_FIELDS = tuple(SharedMember.model_fields)


def member_manifest(members: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Project durable member records onto the wire's fields, leaving out any a record lacks."""
    return [{key: member[key] for key in MEMBER_FIELDS if key in member} for member in members]


class HeartbeatMember(BaseModel):
    """What a host heartbeat carries of one listed member: only what the control plane reads."""

    # Bounded as the answer that names a lost residency is.
    thread_id: StorableName = Field(..., min_length=1, max_length=128)
    activation_generation: DbBigint = Field(0, ge=0)
    process_generation: DbBigint = Field(0, ge=0)
    residency_generation: DbBigint = Field(0, ge=0)
    resident_state: ResidentState = "stopped"


HEARTBEAT_MEMBER_FIELDS = tuple(HeartbeatMember.model_fields)


def heartbeat_members(members: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Project listed members onto what a heartbeat carries, leaving out any a member lacks."""
    return [
        {key: member[key] for key in HEARTBEAT_MEMBER_FIELDS if key in member} for member in members
    ]


class SharedGroupIdentity(BaseModel):
    """Immutable group identity plus its current member manifest."""

    sandbox_id: str = Field(..., min_length=1, max_length=256)
    generation: int = Field(..., ge=1)
    origin_thread_id: str = Field(..., min_length=1, max_length=256)
    runtime_id: str = Field(..., min_length=1, max_length=128)
    runtime_version: str | None = Field(None, max_length=128)
    sandbox_image_digest: str | None = Field(None, max_length=512)
    expected_container_id: str | None = Field(None, min_length=1, max_length=256)
    resident_slot_capacity: int = Field(
        DEFAULT_RESIDENT_SLOTS, ge=MIN_RESIDENT_SLOTS, le=MAX_RESIDENT_SLOTS
    )
    memory_limit: str = Field(DEFAULT_SANDBOX_MEMORY_LIMIT, min_length=1, max_length=32)
    cpu_limit: str = Field(DEFAULT_SANDBOX_CPU_LIMIT, min_length=1, max_length=32)
    disk_limit_mib: int = Field(
        DEFAULT_SANDBOX_DISK_MIB, ge=0, le=MAX_SANDBOX_DISK_MIB, strict=True
    )
    stop_timeout_s: int = Field(DEFAULT_SANDBOX_STOP_TIMEOUT_S, ge=1, le=300)
    members: list[SharedMember] = Field(..., min_length=1, max_length=MAX_RESIDENT_SLOTS)
    #: See ``_Group.start_seq``.
    start_seq: int | None = Field(None, ge=0)
