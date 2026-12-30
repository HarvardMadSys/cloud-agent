"""Recover waiting messages and goals outside the attempt lease reaper."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from cloud_agent.application.turns.sweep import SweepCursor, advance_due_chats
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import number_setting
from cloud_agent.workers.attempts import REAP_INTERVAL_S
from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Awaitable, Callable

    from cloud_agent.source_control.source_control_runtime import GitHubAppSource
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.app")


def _recovery(name: str, operation: Callable[[], Awaitable[Any]], deadline_seconds: float) -> Pass:
    return Pass(
        operation,
        deadline_seconds=deadline_seconds,
        description=f"{name.replace('_', ' ').capitalize()} recovery pass",
        event=f"agent_{name}",
    )


async def run_queued_follow_up_maintenance(store: Storage) -> None:
    """Fail follow-ups whose sandbox was lost without delaying lease recovery."""
    sweep = store.attempt_commands.sweep_queued_follow_ups
    await run_every(REAP_INTERVAL_S, _recovery("queued_follow_up_maintenance", sweep, 30.0))


async def run_conversation_advance(
    store: Storage,
    *,
    github_app: GitHubAppSource | None,
    owners: Any,
    chats_due: asyncio.Event | None = None,
) -> None:
    """Start the next turns that no request started: every 30 seconds, and when ``chats_due`` is set.

    Goals that nothing would look at again are first given a wakeup, or paused. The cursor outlives
    a pass, so that the next one goes on where one was cut short.
    """

    async def repair_goals() -> None:
        result = await store.goals.sweep_goal_scheduling(
            arm_after_seconds=number_setting("goals.arm_after_seconds"),
            stalled_after_seconds=number_setting("goals.stalled_after_seconds"),
        )
        if result["rearmed"] or result["stalled"]:
            logger.warning(
                "agent_goals_recovered",
                extra={
                    "event": "agent_goals_recovered",
                    "rearmed": len(result["rearmed"]),
                    "stalled": len(result["stalled"]),
                    "stalled_thread_ids": result["stalled"],
                },
            )

    sweep = partial(
        advance_due_chats, store, owners=owners, github_app=github_app, cursor=SweepCursor()
    )
    await run_every(
        REAP_INTERVAL_S,
        _recovery("goal_scheduling_maintenance", repair_goals, 30.0),
        _recovery("conversation_advance", sweep, 90.0),
        wake=chats_due,
    )
