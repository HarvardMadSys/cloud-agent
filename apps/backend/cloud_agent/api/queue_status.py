"""Why queued turns are not starting, for the owner waiting and for an admin.

An owner gets the reason alone, and at their own running-turn cap not whose cap it is: that an
administrator gave the account one is not theirs to see here.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api.deps import get_storage, verify_admin_access
from cloud_agent.application.running_turn_exceptions import running_turn_exceptions_may_exist
from cloud_agent.deployment.operational_health import (
    OWNER_VISIBLE_ALARMS,
    QueueStatusReader,
)
from cloud_agent.sandbox_manager.sandbox_manager_routing import lately_refused_our_credential
from cloud_agent.settings import integer_setting
from cloud_agent_shared.shared_protocol import DISK_FULL_RELEASE_REASON

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from cloud_agent.ports import ConversationQueries, HostPoolRepository

logger = logging.getLogger(__name__)

#: How long a read about the owner's own turns may take before the answer goes without it.
OWNER_READ_TIMEOUT_S = 5

#: How long a hand-back for want of disk space says why the turn waits. A turn that a host still
#: takes is handed back again sooner, within 135 s at the longest: it may be claimed after 30 s, a
#: host asks for work every 5 s, the turn's process has 60 s to start, and its request for the
#: sandbox waits at a conflict for 30 and 10 s. Past that nobody has tried it, for another reason.
DISK_FULL_REASON_MAX_AGE_S = 150

OwnerQueueStall = Literal["execution_unconfigured", "queued_without_host", "queue_not_starting"]


class OwnerQueueStatus(BaseModel):
    """Whether turns can start now, as the owner of a waiting turn is told."""

    model_config = ConfigDict(extra="forbid")

    stalled: OwnerQueueStall | None = Field(
        description=(
            "Null when turns are starting. Otherwise why none can: "
            "`execution_unconfigured` (the deployment cannot hand turns to any "
            "server until an administrator finishes its setup), "
            "`queued_without_host` (no server that may run a waiting turn is "
            "online) or `queue_not_starting` (turns wait and none runs)."
        )
    )
    at_running_turn_cap: bool = Field(
        description=(
            "Whether the caller already runs as many turns as they may at once, "
            "so their queued turns wait for one to end. The turn named by "
            "`job_id` is not counted. Always false while `stalled` is set: that "
            "is the reason to show."
        )
    )
    waits_for_server_update: bool = Field(
        description=(
            "Whether the server of the chat of the turn named by `job_id` takes no turns until it "
            "is updated. May be true while `stalled` is set, and is then the reason to show."
        )
    )
    waits_for_removed_server: bool = Field(
        description=(
            "Whether the turn named by `job_id` can only run on a server that was removed. It "
            "starts if an administrator adds that server back; a new chat runs elsewhere. May be "
            "true while `stalled` is set, and is then the reason to show."
        )
    )
    waits_for_disk_space: bool = Field(
        description=(
            "Whether the turn named by `job_id` waits because its server has no "
            "room to save the chat's files from its last run, which happens "
            f"before the chat runs again. It says what the server found in the "
            f"last {DISK_FULL_REASON_MAX_AGE_S} seconds, also while it tries "
            "the turn again. Always false while `stalled` is set."
        )
    )
    waits_for_sandbox_storage: bool = Field(
        description=(
            "Whether the turn named by `job_id` needs a new sandbox and waits because every "
            "server that could run it is short of storage or memory. Always false while "
            "`stalled` or `at_running_turn_cap` is set."
        )
    )
    sandbox_restore_failed: bool = Field(
        description=(
            "Whether the last server that tried to restore the sandbox of the "
            "turn named by `job_id` from its saved copy could not. The copy is "
            "kept, and it is tried again. Always false while `stalled` is set."
        )
    )


class AdminQueueStatus(BaseModel):
    """The queue monitor's decision, with the counts it was made from."""

    model_config = ConfigDict(extra="forbid")

    alarm: str = Field(
        description=(
            "Empty when turns are starting; otherwise `execution_unconfigured`, "
            "`queued_without_host`, `queue_not_starting`, `queued_for_server_update`, "
            "`queued_without_storage`, `sandbox_restore_failing`, `queued_for_removed_host` or "
            "`queue_health_unavailable` (the queue could not be read)."
        )
    )
    queue: dict[str, int] = Field(
        description=(
            "`queued` (turns waiting past the alert age), `unavailable` (of "
            "those, turns no serving host may take), `storage_low` (turns that only "
            "hosts short of storage or memory could take), `update_outstanding` (turns that wait for a "
            "server that takes none until it is updated), `restore_failing` (sandboxes "
            "with a waiting turn that several restores have failed), `host_removed` (turns that "
            "can only run on a server that was removed, in none of the counts before), "
            "`running`, and when the "
            "host and worker signing key is empty `control_signing_key_missing` and "
            "`control_signing_key_in_environment`."
        )
    )
    servers_to_update: list[str] = Field(
        description="The servers that turns wait for and that take none until they are updated, "
        "by name. Empty while `update_outstanding` is 0."
    )
    removed_servers: list[str] = Field(
        description="The removed servers that the turns of `host_removed` wait for, by name. Empty "
        "while that count is 0, and when the names could not be read."
    )
    checked_at: datetime


class _QueueStorage(Protocol):
    host_pool: HostPoolRepository
    conversation_queries: ConversationQueries


_READER = QueueStatusReader()


def get_queue_status_reader() -> QueueStatusReader:
    """This process's one reader, so every page that asks shares its look."""
    return _READER


router = APIRouter(dependencies=[Depends(never_cached)])
administrators = admin_router("/admin")


async def _at_running_turn_cap(
    store: _QueueStorage | None, user_id: str, waiting_job_id: str | None
) -> bool:
    """Whether this owner's running turns have reached their cap; a failed read says nothing.

    The turn being asked about is left out: a host may have just taken it.
    """
    cap = integer_setting("turns.max_running_per_user")
    if store is None or not (cap or running_turn_exceptions_may_exist()):
        return False
    return bool(
        await _owner_read(
            "owner_running_turns_read_failed",
            store.conversation_queries.at_running_turn_cap(
                user_id=user_id, default_cap=cap, except_job_id=waiting_job_id
            ),
        )
    )


async def _waits_for_server_update(
    store: _QueueStorage | None, user_id: str, waiting_job_id: str | None
) -> bool:
    """Whether the one server this turn can run on refuses the control plane until its update."""
    if store is None or waiting_job_id is None:
        return False

    async def refused() -> bool:
        if not await store.conversation_queries.owns_job(job_id=waiting_job_id, user_id=user_id):
            return False
        hosts = await store.host_pool.hosts_waited_for(job_id=waiting_job_id)
        return bool(hosts) and lately_refused_our_credential(hosts[0])

    return bool(await _owner_read("owner_server_update_read_failed", refused()))


async def _waits_for_removed_server(
    store: _QueueStorage | None, user_id: str, waiting_job_id: str | None
) -> bool:
    """Whether only a removed server can run this turn; a failed read is no."""
    if store is None or waiting_job_id is None:
        return False
    return bool(
        await _owner_read(
            "owner_removed_server_read_failed",
            store.host_pool.waits_for_removed_host(job_id=waiting_job_id, user_id=user_id),
        )
    )


async def _waits_for_disk_space(
    store: _QueueStorage | None, user_id: str, waiting_job_id: str | None
) -> bool:
    """Whether a host has just handed this turn back for want of disk space; a failed read is no."""
    if store is None or waiting_job_id is None:
        return False
    reason = await _owner_read(
        "owner_release_reason_read_failed",
        store.conversation_queries.last_release_reason(
            job_id=waiting_job_id, user_id=user_id, max_age_s=DISK_FULL_REASON_MAX_AGE_S
        ),
    )
    return reason == DISK_FULL_RELEASE_REASON


async def _sandbox_restore_failed(
    store: _QueueStorage | None, user_id: str, waiting_job_id: str | None
) -> bool:
    """Whether the last restore of this turn's sandbox failed; a failed read is no."""
    if store is None or waiting_job_id is None:
        return False
    return bool(
        await _owner_read(
            "owner_restore_state_read_failed",
            store.conversation_queries.sandbox_restore_failed(
                job_id=waiting_job_id, user_id=user_id
            ),
        )
    )


async def _waits_for_sandbox_storage(
    store: _QueueStorage | None, user_id: str, waiting_job_id: str | None, queue: dict[str, int]
) -> bool:
    """Whether this turn is one of those that no host has storage for; a failed read is no.

    The queue's own count decides first, so that this is asked only while such turns wait.
    """
    if store is None or waiting_job_id is None or not queue.get("storage_low"):
        return False
    return bool(
        await _owner_read(
            "owner_sandbox_storage_read_failed",
            store.host_pool.waits_for_sandbox_storage(
                job_id=waiting_job_id,
                user_id=user_id,
                expected_deployment_sha=os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
            ),
        )
    )


async def _owner_read[Answer](failed_event: str, read: Awaitable[Answer]) -> Answer | None:
    """One read about the owner's turns, or ``None`` when it fails or takes too long."""
    try:
        async with asyncio.timeout(OWNER_READ_TIMEOUT_S):
            return await read
    except Exception:
        logger.warning(failed_event, exc_info=True)
        return None


@router.get("/v1/agent/queue-status", response_model=OwnerQueueStatus, tags=["jobs"])
async def owner_queue_status(
    job_id: str | None = Query(
        default=None,
        max_length=128,
        description="The caller's waiting turn, left out of their running turns.",
    ),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _QueueStorage | None = Depends(get_storage),
    reader: QueueStatusReader = Depends(get_queue_status_reader),
) -> OwnerQueueStatus:
    """Why queued turns are not starting, without counts or names; null when they are."""
    status = await reader.status(None if store is None else store.host_pool)
    updating = await _waits_for_server_update(store, user["user_id"], job_id)
    removed = await _waits_for_removed_server(store, user["user_id"], job_id)
    if status.alarm in OWNER_VISIBLE_ALARMS:
        return OwnerQueueStatus(
            stalled=cast("OwnerQueueStall", status.alarm),
            at_running_turn_cap=False,
            waits_for_server_update=updating,
            waits_for_removed_server=removed,
            waits_for_disk_space=False,
            waits_for_sandbox_storage=False,
            sandbox_restore_failed=False,
        )
    at_cap = await _at_running_turn_cap(store, user["user_id"], job_id)
    return OwnerQueueStatus(
        stalled=None,
        at_running_turn_cap=at_cap,
        waits_for_server_update=updating,
        waits_for_removed_server=removed,
        waits_for_disk_space=await _waits_for_disk_space(store, user["user_id"], job_id),
        waits_for_sandbox_storage=not at_cap
        and await _waits_for_sandbox_storage(store, user["user_id"], job_id, status.queue),
        sandbox_restore_failed=await _sandbox_restore_failed(store, user["user_id"], job_id),
    )


@administrators.get("/agent/queue-status", response_model=AdminQueueStatus)
async def admin_queue_status(
    _admin_id: str = Depends(verify_admin_access),
    store: _QueueStorage | None = Depends(get_storage),
    reader: QueueStatusReader = Depends(get_queue_status_reader),
) -> AdminQueueStatus:
    """The queue monitor's decision now, with its counts."""
    status = await reader.status(None if store is None else store.host_pool)
    return AdminQueueStatus(
        alarm=status.alarm,
        queue=status.queue,
        checked_at=status.checked_at,
        servers_to_update=list(status.servers_to_update),
        removed_servers=list(status.removed_servers),
    )


router.include_router(administrators)
