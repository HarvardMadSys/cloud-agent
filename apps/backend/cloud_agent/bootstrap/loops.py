"""Every background loop of the control plane, each as one definition.

The runner (:mod:`cloud_agent.bootstrap.background_loops`) starts, restarts and stops what is
listed, and these names are the only values of the metrics' label ``loop``.

To add a loop:

- List it below, in the place where it should start. Its ``stop_place`` is the next free number,
  unless shutdown must wait for it before another one: the numbers are 1 to the number of loops,
  each used once, so the later ones then move up by one.
- Its function takes :func:`~cloud_agent.domain.loop_passes.pass_recorder` once at its start and
  calls it after each pass in which nothing failed. ``every`` in ``workers/periodic.py`` does so.
  Otherwise the loop counts as failing, and raises the alert for it.
- What it needs and no loop needed before is a new field of ``MainNeeds``, or of ``ListenerNeeds``
  for a relay's loop, and is given in ``bootstrap/lifespan.py``.
- Add its name and its place to ``_LOOPS`` in ``tests/unit/test_loop_list.py``.

No setting decides whether a loop starts. One that a setting turns off reads the setting on each
pass, so that a saved change needs no restart.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent import settings
from cloud_agent.accounts.delivery import DeliveryMailer
from cloud_agent.application.account_broadcasts import BROADCAST_INTERVAL_S
from cloud_agent.application.owner_termination import ENFORCEMENT_INTERVAL_S
from cloud_agent.bootstrap.background_loops import Loop
from cloud_agent.deployment.operational_health import monitor_queue
from cloud_agent.mcp.runtime import HOST_MAINTENANCE_INTERVAL_S, maintain_host_sessions
from cloud_agent.workers import (
    agent_memory,
    attempt_summaries,
    capacity_history,
    environment_maintenance,
    notification_maintenance,
    profiling_control,
    residency_ends,
    running_turn_exceptions,
    sandbox_deletion,
    sandbox_move_out,
)
from cloud_agent.workers.account_access import run_account_access_enforcement
from cloud_agent.workers.account_broadcasts import run_account_broadcasts
from cloud_agent.workers.attempts import REAP_INTERVAL_S, reap_expired_attempts
from cloud_agent.workers.notifications import listen
from cloud_agent.workers.recovery_maintenance import (
    run_goal_scheduling_maintenance,
    run_goal_wakeup_maintenance,
    run_pending_message_maintenance,
    run_queued_follow_up_maintenance,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.accounts.directory import LocalOwnerDirectory
    from cloud_agent.accounts.mail import AccountMailer
    from cloud_agent.mcp.catalog import McpCatalog
    from cloud_agent.source_control.source_control_runtime import GitHubAppSource
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.workers.change_wakes import NotifyOutbox
    from cloud_agent.workers.compute_resources import ComputeResourceWorker
    from cloud_agent.workers.notifications import Receiver


@dataclass(frozen=True, kw_only=True)
class ListenerNeeds:
    """What the loops of every listener need: the main process's and each relay's."""

    storage: Storage


@dataclass(frozen=True, kw_only=True)
class MainNeeds(ListenerNeeds):
    """What the loops of the main process need."""

    owners: LocalOwnerDirectory
    github_app: GitHubAppSource
    #: ``None`` sends account mail by the transport that the settings select.
    mailer: AccountMailer | None
    mcp_catalog: McpCatalog
    compute_worker: ComputeResourceWorker
    profiling_policy_worker: profiling_control.ProfilingPolicyWorker
    #: Where the listening connection connects, whom it wakes and what it sends.
    database_url: str
    receivers: Sequence[Receiver]
    outbox: NotifyOutbox


SETTINGS: Loop[ListenerNeeds] = Loop(
    name="settings_task",
    run=lambda needs: settings.synchronize_settings(needs.storage.settings),
    interval=settings.SYNCHRONIZE_INTERVAL_S,
    stop_place=1,
    shares="the settings in memory, which every route reads",
)

MCP_SESSIONS: Loop[ListenerNeeds] = Loop(
    name="mcp_maintenance_task",
    run=lambda needs: maintain_host_sessions(needs.storage),
    interval=HOST_MAINTENANCE_INTERVAL_S,
    stop_place=2,
    shares="the upstream MCP sessions that tool calls and connection tests open",
)

#: What each relay runs. Every process keeps its own settings and its own MCP sessions.
RELAY_LOOPS: tuple[Loop[ListenerNeeds], ...] = (SETTINGS, MCP_SESSIONS)

#: What the main process runs, in the order the loops start. Exactly one process on a database may
#: run those that are not in ``RELAY_LOOPS``: a second would reap every lease twice.
MAIN_LOOPS: tuple[Loop[MainNeeds], ...] = (
    SETTINGS,
    Loop(
        name="compute_resource_task",
        run=lambda needs: needs.compute_worker.run(),
        # Of its scheduler. Its workers ask for an operation every 5 seconds.
        interval="compute.poll_seconds",
        stop_place=19,
        shares="the connections to hosts' Sandbox Managers, the providers' sessions "
        "(`ComputeCommands.registry`), and whether any account has its own cap on running turns",
    ),
    Loop(
        name="mcp_catalog_task",
        run=lambda needs: needs.mcp_catalog.run(),
        interval="mcp_catalog_sync_seconds",
        stop_place=3,
        shares="the MCP server directory that the search route reads (`McpCatalog.snapshot`)",
    ),
    Loop(
        name="reaper_task",
        run=lambda needs: reap_expired_attempts(needs.storage),
        interval=REAP_INTERVAL_S,
        stop_place=4,
        shares="the connections to hosts' Sandbox Managers, which it closes for idle and removed "
        "hosts, and the event streams that it wakes (`ProcessWakes`)",
    ),
    Loop(
        name="residency_ends_task",
        run=lambda needs: residency_ends.run_residency_ends(needs.storage),
        interval=residency_ends.RESIDENCY_ENDS_INTERVAL_S,
        stop_place=5,
        shares="the connections to hosts' Sandbox Managers",
    ),
    Loop(
        name="environment_maintenance_task",
        run=lambda needs: environment_maintenance.run_environment_maintenance(
            needs.storage.environments, needs.storage.environment_snapshots
        ),
        interval=environment_maintenance.ENVIRONMENT_MAINTENANCE_INTERVAL_S,
        stop_place=6,
        shares=None,
    ),
    Loop(
        name="notification_maintenance_task",
        run=lambda needs: notification_maintenance.run_notification_maintenance(needs.storage),
        interval=notification_maintenance.INTERVAL_S,
        stop_place=7,
        shares=None,
    ),
    Loop(
        name="queued_follow_up_maintenance_task",
        run=lambda needs: run_queued_follow_up_maintenance(needs.storage),
        interval=REAP_INTERVAL_S,
        stop_place=8,
        shares=None,
    ),
    Loop(
        name="goal_wakeup_maintenance_task",
        run=lambda needs: run_goal_wakeup_maintenance(
            needs.storage, github_app=needs.github_app, owners=needs.owners
        ),
        interval=REAP_INTERVAL_S,
        stop_place=9,
        shares="the GitHub App's tokens and repository answers, and the renewals of owners' "
        "GitHub tokens under way",
    ),
    Loop(
        name="goal_scheduling_maintenance_task",
        run=lambda needs: run_goal_scheduling_maintenance(needs.storage),
        interval=REAP_INTERVAL_S,
        stop_place=10,
        shares=None,
    ),
    Loop(
        name="pending_message_maintenance_task",
        run=lambda needs: run_pending_message_maintenance(
            needs.storage, github_app=needs.github_app, owners=needs.owners
        ),
        interval=REAP_INTERVAL_S,
        stop_place=11,
        shares="the GitHub App's tokens and repository answers, and the renewals of owners' "
        "GitHub tokens under way",
    ),
    Loop(
        name="sandbox_deletion_task",
        run=lambda needs: sandbox_deletion.coordinate_sandbox_deletions(needs.storage),
        # Of its requests. Its sweep of deleted chats' sandboxes runs every minute.
        interval=sandbox_deletion.POLL_SECONDS,
        stop_place=12,
        shares="the connections to hosts' Sandbox Managers",
    ),
    Loop(
        name="sandbox_move_out_task",
        run=lambda needs: sandbox_move_out.coordinate_move_out(needs.storage),
        interval=sandbox_move_out.MOVE_OUT_SWEEP_SECONDS,
        stop_place=13,
        shares=None,
    ),
    Loop(
        name="capacity_task",
        run=lambda needs: capacity_history.prune_host_capacity_history(needs.storage.host_capacity),
        interval=capacity_history.PRUNE_INTERVAL_S,
        stop_place=14,
        shares=None,
    ),
    Loop(
        name="attempt_summaries_task",
        run=lambda needs: attempt_summaries.keep_attempt_summaries(needs.storage.attempt_summaries),
        interval=attempt_summaries.INTERVAL_S,
        stop_place=15,
        shares=None,
    ),
    Loop(
        name="trajectory_conversion_task",
        run=lambda needs: attempt_summaries.convert_trajectories(needs.storage),
        interval=attempt_summaries.INTERVAL_S,
        stop_place=24,
        shares=None,
    ),
    Loop(
        name="agent_memory_task",
        run=lambda needs: agent_memory.maintain_agent_memories(needs.storage.agent_memory),
        interval=agent_memory.PURGE_INTERVAL_S,
        stop_place=16,
        shares=None,
    ),
    Loop(
        name="account_access_task",
        run=lambda needs: run_account_access_enforcement(needs.storage),
        interval=ENFORCEMENT_INTERVAL_S,
        stop_place=20,
        shares="the connections to hosts' Sandbox Managers",
    ),
    Loop(
        name="account_broadcast_task",
        run=lambda needs: run_account_broadcasts(needs.storage, needs.mailer or DeliveryMailer()),
        interval=BROADCAST_INTERVAL_S,
        stop_place=21,
        shares="the few threads that hand mail to its server (`accounts.mail_threads`)",
    ),
    Loop(
        name="running_turn_exceptions_task",
        run=lambda needs: running_turn_exceptions.run_running_turn_exceptions(needs.storage),
        interval=running_turn_exceptions.RUNNING_TURN_EXCEPTIONS_INTERVAL_S,
        stop_place=22,
        shares="whether any account has its own cap on running turns, which every claim reads",
    ),
    # Only in the main process, where file and terminal requests begin.
    Loop(
        name="profiling_policy_task",
        run=lambda needs: needs.profiling_policy_worker.run(),
        # 5 seconds while a profiling run is on, and at once when the admin route wakes it.
        interval=profiling_control.IDLE_INTERVAL_S,
        stop_place=18,
        shares="the profiling policy that file and terminal requests read, and the wake-up from "
        "the admin route",
    ),
    Loop(
        name="queue_monitor_task",
        run=lambda needs: monitor_queue(needs.storage.host_pool),
        interval="queue_monitor_interval_s",
        stop_place=17,
        shares="the connections to hosts' Sandbox Managers, which of them refuse this "
        "deployment's credential, and whether any account has its own cap on running turns",
    ),
    # The one connection that hears every wake-up, and sends the outbox.
    Loop(
        name="notification_listener_task",
        run=lambda needs: listen(needs.database_url, needs.receivers, needs.outbox),
        interval=None,
        stop_place=23,
        shares="the signals that event streams, change streams and waiting hosts are woken by, "
        "and the outbox that commits fill",
    ),
    MCP_SESSIONS,
)
