"""A residency's lease length, and closing the member processes a release ended."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import number_setting
from cloud_agent_shared.contract.call import Unread
from cloud_agent_shared.contract.manager_members import RESIDENCY_LOST, SharedResidencyLostRequest
from cloud_agent_shared.contract.manager_sessions import (
    STOP_TURN,
    LeftOfMember,
    SharedStopTurnRequest,
)
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from pydantic import BaseModel

    from cloud_agent.domain.residency import EndedResidencies
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.api.hosts")


#: The owner is waiting; the host's residency heartbeat finishes what this leaves.
RELEASED_RESIDENCY_CLOSE_TIMEOUT_S = 5.0
RELEASED_RESIDENCY_CLOSE_CONCURRENCY = 16


def residency_ttl_s() -> float:
    """Read the current lease duration for newly established or renewed residents."""
    return number_setting("residency_ttl_s")


async def _interrupt(store: Storage, turn: dict[str, Any]) -> None:
    """Ask a stopped turn's host to interrupt it now; its runner else learns of the Stop later."""
    from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host

    try:
        host = await store.host_pool.get_host(host=str(turn["host"]))
        manager = sandbox_manager_for_host(host) if host is not None else None
        if manager is not None:
            stop = SharedStopTurnRequest.model_construct(owner=f"attempt:{turn['attempt_id']}")
            await manager.send(STOP_TURN, stop, reading=Unread, thread_id=str(turn["thread_id"]))
    except Exception as exc:
        logger.warning(
            "agent_stopping_turn_interrupt_failed",
            extra={
                "event": "agent_stopping_turn_interrupt_failed",
                "thread_id": turn["thread_id"],
                "attempt_id": turn["attempt_id"],
                "error_type": type(exc).__name__,
            },
        )


async def close_residency[Part: BaseModel](
    host: SandboxManagerClient, member: Mapping[str, Any], reading: type[Part]
) -> Part:
    """Have the host close the member's process of the residency ``generation``, and no later one."""
    lost = SharedResidencyLostRequest.model_construct(generation=int(member["generation"]))
    return await host.send(
        RESIDENCY_LOST, lost, reading=reading, thread_id=str(member["thread_id"])
    )


async def close_released_residencies(
    store: Storage,
    released: Iterable[dict[str, Any]],
    stopping: Iterable[dict[str, Any]] = (),
) -> None:
    """Close each released member process and interrupt each stopping turn now.

    Best-effort, a bounded few at a time. The change has committed: a released generation
    authorizes nothing more, and a stopping turn's residency ends with it.
    """
    from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host

    rows = list(released)
    turns = list(stopping)
    if not rows and not turns:
        return
    closing = asyncio.Semaphore(RELEASED_RESIDENCY_CLOSE_CONCURRENCY)

    async def close_one(row: dict[str, Any]) -> None:
        with bind(thread_id=row.get("thread_id")):
            async with closing:
                try:
                    host = await store.host_pool.get_host(host=str(row["host"]))
                    manager = sandbox_manager_for_host(host) if host is not None else None
                    if manager is not None:
                        await close_residency(manager, row, Unread)
                except Exception:
                    logger.warning(
                        "agent_released_residency_close_failed",
                        exc_info=True,
                        extra={
                            "event": "agent_released_residency_close_failed",
                            "thread_id": row.get("thread_id"),
                            "generation": row.get("generation"),
                        },
                    )

    async def interrupt_one(turn: dict[str, Any]) -> None:
        with bind(thread_id=turn.get("thread_id"), attempt_id=turn.get("attempt_id")):
            async with closing:
                await _interrupt(store, turn)

    try:
        async with asyncio.timeout(RELEASED_RESIDENCY_CLOSE_TIMEOUT_S):
            await asyncio.gather(
                # The turns first: they are what still spends.
                *(interrupt_one(turn) for turn in turns),
                *(close_one(row) for row in rows),
            )
    except TimeoutError:
        logger.warning(
            "agent_released_residency_close_timed_out",
            extra={
                "event": "agent_released_residency_close_timed_out",
                "threads": [row.get("thread_id") for row in [*turns, *rows]],
            },
        )


async def free_deleted_places(store: Storage, *, job_id: str) -> bool:
    """Free the places that deleted chats still have in this turn's sandbox; whether any is free.

    Deleting a chat has its host close its process, but no heartbeat reports that while the
    sandbox runs. A host that does not confirm it leaves the place taken until the sandbox stops.
    """
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
    from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host

    async def ended(manager: SandboxManagerClient, member: dict[str, Any]) -> bool:
        try:
            left = await close_residency(manager, member, LeftOfMember)
        except SandboxManagerError as exc:
            # A manager that was restarted knows only the chats it was given since, and so has no
            # process of this one. What its CLI may have left in the sandbox ends as the next chat's
            # CLI starts: every start first ends the processes of its place.
            if exc.workspace_gone and exc.explained:
                return True
            raise
        # Zero once closed; a process of another residency is not the one asked about.
        return (left.residency_generation, left.busy, left.terminal_count) == (0, False, 0)

    async def close(member: dict[str, Any]) -> bool:
        thread_id = str(member["thread_id"])
        try:
            host = await store.host_pool.get_host(host=str(member["host"]))
            manager = sandbox_manager_for_host(host) if host is not None else None
            if manager is None or not await ended(manager, member):
                return False
        except Exception as exc:
            logger.warning(
                "agent_deleted_chat_close_failed",
                extra={
                    "event": "agent_deleted_chat_close_failed",
                    "thread_id": thread_id,
                    "error_type": type(exc).__name__,
                },
            )
            return False
        await store.residency.deleted_member_closed(
            thread_id=thread_id, generation=int(member["generation"])
        )
        return True

    async def close_one(member: dict[str, Any]) -> bool:
        with bind(thread_id=member.get("thread_id")):
            return await close(member)

    members = await store.residency.deleted_members(job_id=job_id)
    try:
        async with asyncio.timeout(RELEASED_RESIDENCY_CLOSE_TIMEOUT_S):
            return any(await asyncio.gather(*(close_one(member) for member in members)))
    except TimeoutError:
        # Those that did answer are recorded.
        return True


async def end_stale_residencies(store: Storage, *, connection_id: str) -> EndedResidencies:
    """End what still runs on an older state of a connection, after its change committed."""
    ended = await store.residency.end_stale_residencies(connection_id=connection_id)
    await close_released_residencies(store, ended.released, ended.stopping)
    return ended


async def close_due_residencies(store: Storage, thread_id: str | None = None) -> None:
    """Close the processes of stopped turns that have ended, or did not end in time."""
    due = await store.residency.end_due_residencies(thread_id=thread_id)
    if due:
        await close_released_residencies(store, due)
        await store.residency.residencies_closed(due)


async def finish_ended_residencies(store: Storage) -> None:
    """One pass: finish what a change or a Stop left half done, such as when this process died."""
    ended = await store.residency.end_stale_residencies()
    # Asked again: a turn whose host did not answer would spend until its runner hears of it.
    turns = await store.residency.stopping_turns()
    await close_released_residencies(store, ended.released, turns)
    await close_due_residencies(store)
