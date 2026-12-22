"""Why queued turns are not starting, for the owner waiting and for an admin.

The queue monitor (``deployment.operational_health``) already decides whether
the deployment can start turns, but it tells only the log and an optional
webhook. On staging no turn started for 57 hours while every turn just showed
"queued" (#1532). These two reads give the same decision to the people who see
the queue: the owner of a waiting turn gets the reason alone, and an
administrator gets the counts it was decided from.

Turns can also start while one owner's wait: that owner already runs as many
as they may, by ``turns.max_running_per_user`` or by their account's own cap.
The owner is told that too, but not which of the two it is: that an
administrator gave the account a cap of its own is not theirs to see here. It
is about one owner, so it is read for each request and never put in the
reader's shared look.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage, verify_admin_access
from cloud_agent.application.running_turn_exceptions import running_turn_exceptions_may_exist
from cloud_agent.deployment.operational_health import (
    OWNER_VISIBLE_ALARMS,
    QueueStatusReader,
)
from cloud_agent.settings import integer_setting

if TYPE_CHECKING:
    from cloud_agent.ports import ConversationQueries, HostPoolRepository

logger = logging.getLogger(__name__)

#: How long counting an owner's running turns may take before the answer goes
#: out without it.
OWNER_COUNT_TIMEOUT_S = 5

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


class AdminQueueStatus(BaseModel):
    """The queue monitor's decision, with the counts it was made from."""

    model_config = ConfigDict(extra="forbid")

    alarm: str = Field(
        description=(
            "Empty when turns are starting; otherwise `execution_unconfigured`, "
            "`queued_without_host`, `queue_not_starting` or "
            "`queue_health_unavailable` (the queue could not be read)."
        )
    )
    queue: dict[str, int] = Field(
        description=(
            "`queued` (turns waiting past the alert age), `unavailable` (of "
            "those, turns no serving host may take), `running`, and when the "
            "sandbox manager credential is empty `sandbox_manager_credential_missing` "
            "and `sandbox_manager_credential_in_environment`; when the host and "
            "worker signing key is, `control_signing_key_missing` and "
            "`control_signing_key_in_environment`."
        )
    )
    checked_at: datetime


class _QueueStorage(Protocol):
    host_pool: HostPoolRepository
    conversation_queries: ConversationQueries


_READER = QueueStatusReader()


def get_queue_status_reader() -> QueueStatusReader:
    """This process's one reader, so every page that asks shares its look."""
    return _READER


def _no_store(response: Response) -> None:
    """A stale answer would say turns start, or do not, when that has changed."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(dependencies=[Depends(_no_store)])
#: Its own router, so the admin guard covers any route added to it. It is
#: served through ``router``, below.
admin_router = APIRouter(
    prefix="/admin", dependencies=[Depends(_no_store), Depends(verify_admin_access)]
)


async def _at_running_turn_cap(
    store: _QueueStorage | None, user_id: str, waiting_job_id: str | None
) -> bool:
    """Whether this owner's running turns have reached their effective cap, read now.

    The turn being asked about is left out: a host may have just taken it, and
    it does not wait for itself. Only the owner's own turns are counted, so
    another owner's id changes nothing and tells nothing.

    With no cap and no account with its own, nothing is read. A failed read says nothing, as a failed look
    at the queue does.
    """
    cap = integer_setting("turns.max_running_per_user")
    if store is None or not (cap or running_turn_exceptions_may_exist()):
        return False
    try:
        async with asyncio.timeout(OWNER_COUNT_TIMEOUT_S):
            return await store.conversation_queries.at_running_turn_cap(
                user_id=user_id, default_cap=cap, except_job_id=waiting_job_id
            )
    except Exception:
        logger.warning("owner_running_turns_read_failed", exc_info=True)
        return False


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
    if status.alarm in OWNER_VISIBLE_ALARMS:
        return OwnerQueueStatus(
            stalled=cast("OwnerQueueStall", status.alarm), at_running_turn_cap=False
        )
    return OwnerQueueStatus(
        stalled=None,
        at_running_turn_cap=await _at_running_turn_cap(store, user["user_id"], job_id),
    )


@admin_router.get("/agent/queue-status", response_model=AdminQueueStatus)
async def admin_queue_status(
    _admin_id: str = Depends(verify_admin_access),
    store: _QueueStorage | None = Depends(get_storage),
    reader: QueueStatusReader = Depends(get_queue_status_reader),
) -> AdminQueueStatus:
    """The queue monitor's decision now, with its counts."""
    status = await reader.status(None if store is None else store.host_pool)
    return AdminQueueStatus(alarm=status.alarm, queue=status.queue, checked_at=status.checked_at)


router.include_router(admin_router)
