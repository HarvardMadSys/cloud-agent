"""Run queue and goal recovery outside the attempt lease reaper."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from cloud_agent.application.pending_messages import QueueSweep, settle_waiting_queues
from cloud_agent.goals.controller import run_goal_wakeups
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import number_setting
from cloud_agent.workers.attempts import REAP_INTERVAL_S
from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.application.pending_messages import QueueStorage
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


async def run_goal_wakeup_maintenance(
    store: Storage, *, github_app: GitHubAppSource, owners: Any
) -> None:
    """Consume durable goal wakeups independently of attempt lease recovery."""
    consume = partial(run_goal_wakeups, store=store, github_app=github_app, owners=owners)
    await run_every(REAP_INTERVAL_S, _recovery("goal_wakeup_maintenance", consume, 90.0))


async def run_goal_scheduling_maintenance(store: Storage) -> None:
    """Recover or pause goals whose scheduling obligation is missing."""

    async def sweep() -> None:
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

    await run_every(REAP_INTERVAL_S, _recovery("goal_scheduling_maintenance", sweep, 30.0))


async def run_pending_message_maintenance(
    store: QueueStorage,
    *,
    github_app: GitHubAppSource | None = None,
    owners: Any | None = None,
    interval_seconds: float = REAP_INTERVAL_S,
    deadline_seconds: float = 90.0,
) -> None:
    """Settle owners' waiting queues, whose checks can wait on GitHub.

    The cursor outlives a pass, so one the deadline cuts short resumes at the
    queue it was on.
    """
    settle = partial(
        settle_waiting_queues, store, owners=owners, github_app=github_app, sweep=QueueSweep()
    )
    await run_every(
        interval_seconds, _recovery("pending_message_maintenance", settle, deadline_seconds)
    )
