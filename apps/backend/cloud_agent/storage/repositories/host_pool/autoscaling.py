"""The autoscaler's observation of demand and capacity."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.domain.host_pool import HOST_ONLINE
from cloud_agent.domain.sandbox_group import DeletionState, GroupState
from cloud_agent.ports.host_pool import HostPoolRepository
from cloud_agent.sandbox_archive.sandbox_archive_credentials import stored_archive_policy
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS
from cloud_agent.storage._sql.compute_admission import host_compute_admission, lock_compute_topology
from cloud_agent.storage._sql.environment_runs import (
    env_run_blocks_host,
    env_run_holds_slot,
)
from cloud_agent.storage._sql.hosts import (
    HOST_CAPACITY_COLUMNS,
    HOST_COLUMNS,
    UNDELETED_GROUP_SQL,
)
from cloud_agent.storage._sql.jobs import runnable_queued_turn
from cloud_agent.storage._sql.sandbox import restore_claim_due
from cloud_agent.storage._sql.turn_caps import running_places
from cloud_agent.storage.repositories.host_pool._common import HostPoolBase
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError
from cloud_agent_shared.sandbox_restore import MAX_RESTORE_ATTEMPTS

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any


#: A host's sandbox runtime, as it reported it, and its free slots.
_HostCapacity = tuple[str | None, int]


def _job_matches_host(execution_profile: str, sandbox_runtime: str | None) -> bool:
    """Mirror the execution-profile half of a new-group claim."""
    return execution_profile == "trusted-v1" or (
        execution_profile == "untrusted-kata-v1" and sandbox_runtime == KATA_RUNTIME
    )


def _maximum_compatible_jobs(jobs: Sequence[str], hosts: Sequence[_HostCapacity]) -> int:
    """How many of ``jobs`` the hosts' free slots hold at once.

    Kata turns take the Kata slots first; trusted turns fit whatever is left on any host.
    """
    kata_slots = sum(max(0, free) for runtime, free in hosts if runtime == KATA_RUNTIME)
    slots = sum(max(0, free) for _runtime, free in hosts)
    kata = min(sum(job == "untrusted-kata-v1" for job in jobs), kata_slots)
    return kata + min(sum(job == "trusted-v1" for job in jobs), slots - kata)


#: The runnable queued turns, of these owners, of chats that already have a
#: sandbox a claim may continue, with the Host each needs: the group's own, or
#: for a ``cold`` group any but the one that still names its container
#: (``left_host``). Parameter: the owners.
_RETAINED_TURNS_SQL = f"""
    SELECT j.user_id, j.created_at, j.id, t.execution_profile, g.host,
           g.state = {GroupState.COLD.sql} AS cold,
           CASE WHEN g.container_id IS NOT NULL THEN g.host END AS left_host
    FROM agent_jobs j
    JOIN agent_threads t ON t.id = j.thread_id
    JOIN agent_thread_sandbox_memberships m ON m.thread_id = j.thread_id
    JOIN agent_sandboxes g ON g.id = m.sandbox_id
    WHERE {runnable_queued_turn("j")}
      AND j.user_id = ANY($1::text[])
      AND m.fork_operation_id IS NULL
      AND m.context_status <> 'lost' AND m.native_state <> 'lost'
      AND g.stop_requested_at IS NULL AND {UNDELETED_GROUP_SQL}
      AND (
            g.state IN (
                {GroupState.PROVISIONING.sql}, {GroupState.STARTING.sql},
                {GroupState.RUNNING.sql}, {GroupState.STOPPED.sql}
            )
            OR (
                g.state = {GroupState.COLD.sql} AND g.restore_checkpoint_id IS NOT NULL
                AND g.restore_attempts < {MAX_RESTORE_ATTEMPTS}
                AND {restore_claim_due("g.restore_attempts", "g.last_activity_at")}
            )
      )
"""


def _take_ready_slot(turn: Any, ready: dict[str, _HostCapacity], *, restores: bool) -> bool:
    """Give a retained turn a free slot of a ``ready`` Host that may take it, if there is one."""
    if turn["cold"]:
        hosts = [host for host in ready if restores and host != turn["left_host"]]
    else:
        hosts = [turn["host"]]
    for host in hosts:
        shape, free = ready.get(host, (None, 0))
        if free > 0 and _job_matches_host(turn["execution_profile"], shape):
            ready[host] = (shape, free - 1)
            return True
    return False


async def _within_running_turns_cap(
    conn: Any,
    turns: Sequence[Any],
    *,
    default: int,
    exceptions: bool,
    ready_hosts: dict[str, _HostCapacity],
    restores: bool,
) -> list[Any]:
    """Those of the waiting ``turns`` that their owner's cap on running turns lets start.

    An owner's free places go to their waiting turns oldest first, as a claim hands them out,
    turns in claim backoff last. A turn whose chat already has a sandbox takes its place too,
    but only when one of ``ready_hosts`` has a free slot for it. ``default`` is the
    deployment's cap, which an account's own replaces; with neither, every turn is kept.

    ``ready_hosts`` passed every condition of a claim of a new group, more than a retained
    turn needs, so this errs toward adding a server nobody needs, never toward leaving a new
    chat waiting for one nobody adds.
    """
    if not (default or exceptions) or not turns:
        return list(turns)
    owners = list({row["user_id"] for row in turns})
    places = await running_places(conn, owners, default=default)
    retained = await conn.fetch(_RETAINED_TURNS_SQL, owners)
    waiting = [(False, row["created_at"], row["id"], True, row) for row in retained]
    waiting += [(not row["claimable"], row["created_at"], row["id"], False, row) for row in turns]
    ready = dict(ready_hosts)
    kept: list[Any] = []
    for _backoff, _created_at, _id, has_sandbox, turn in sorted(waiting, key=lambda w: w[:3]):
        left = places[turn["user_id"]]
        if left == 0:
            continue
        if has_sandbox and not _take_ready_slot(turn, ready, restores=restores):
            continue
        if left is not None:
            places[turn["user_id"]] = left - 1
        if not has_sandbox:
            kept.append(turn)
    return kept


class AutoscalingMixin(HostPoolBase, HostPoolRepository):
    """Observe the pool for the autoscaler."""

    @override
    async def autoscaling_observation(
        self,
        *,
        expected_deployment_sha: str,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction(isolation="repeatable_read"):
            # The row itself, not ``lock_runner_policy``: this transaction's first
            # statement fixes what it reads. Every policy writer locks the row.
            policy = await conn.fetchrow(
                """
                SELECT active_host, sandbox_archive_settings, sandbox_archive_revision
                FROM agent_runner_policy WHERE id FOR SHARE
                """
            )
            await lock_compute_topology(conn)
            observed_at = await conn.fetchval("SELECT NOW()")
            job_rows = await conn.fetch(
                f"""
                SELECT t.execution_profile, j.user_id, j.created_at, j.id,
                       {runnable_queued_turn("j")} AS claimable
                FROM agent_jobs j
                JOIN agent_threads t ON t.id=j.thread_id
                WHERE {runnable_queued_turn("j", including_backoff=True)}
                  AND NOT EXISTS (
                      SELECT 1 FROM agent_thread_sandbox_memberships m
                      WHERE m.thread_id=j.thread_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM agent_jobs parent
                      WHERE parent.id=j.parent_job_id AND parent.state='succeeded'
                  )
                ORDER BY j.created_at, j.id
                """
            )
            try:
                archive_policy = stored_archive_policy(policy)
            except SandboxArchivePolicyError:
                archive_policy = None
            rows = await conn.fetch(
                f"""
                SELECT {HOST_COLUMNS}, {HOST_CAPACITY_COLUMNS}, n.allocation_id,
                       (am.allocation_id IS NOT NULL) AS autoscaler_owned,
                       (SELECT COUNT(*) FROM agent_sandboxes g
                        WHERE g.host=h.host AND g.deletion_state<>{DeletionState.DELETED.sql})
                           AS retained_groups
                FROM agent_runner_hosts h
                LEFT JOIN agent_compute_nodes n ON n.id=h.compute_node_id
                LEFT JOIN agent_cloudlab_autoscaling_members am
                  ON am.allocation_id=n.allocation_id AND am.state<>'released'
                ORDER BY h.host
                """
            )

            hosts: list[dict[str, Any]] = []
            #: The Hosts a claim could put a new group on now, with their free slots.
            ready_hosts: dict[str, _HostCapacity] = {}
            templates: list[tuple[str, str | None]] = []
            free_slots = 0
            active_tests = {
                row["host"]: int(row["count"])
                for row in await conn.fetch(
                    f"SELECT host,COUNT(*) AS count FROM agent_environment_runs WHERE host IS NOT NULL AND {env_run_holds_slot()} GROUP BY host"
                )
            }
            cleanup_blocked_hosts = {
                row["host"]
                for row in await conn.fetch(
                    "SELECT DISTINCT host FROM agent_environment_runs WHERE host IS NOT NULL "
                    f"AND {env_run_blocks_host()}"
                )
            }
            for raw in rows:
                host = self._host_row_to_dict(raw)
                host["allocation_id"] = raw["allocation_id"]
                host["retained_groups"] = int(raw["retained_groups"])
                hosts.append(host)

                capabilities = host.get("capabilities") or []
                heartbeat = host.get("last_heartbeat_at")
                deployment_ready = any(
                    isinstance(capability, str)
                    and capability.startswith("shared-sandbox-deployment:")
                    for capability in capabilities
                ) and (
                    not expected_deployment_sha
                    or f"shared-sandbox-deployment:{expected_deployment_sha}" in capabilities
                )
                archive_ready = bool(
                    archive_policy is not None
                    and (
                        not archive_policy.enabled
                        or host.get("sandbox_archive_settings_applied_revision")
                        == archive_policy.revision
                    )
                )
                fresh = (
                    bool(
                        heartbeat is not None
                        and (observed_at - heartbeat).total_seconds() <= FRESH_AFTER_SECONDS
                    )
                    and host["host"] not in cleanup_blocked_hosts
                )
                if not (
                    host.get("status") == HOST_ONLINE
                    and host.get("enrolled")
                    and not host.get("launch_error")
                    and fresh
                    and (policy is None or policy["active_host"] in (None, host["host"]))
                    and "shared-sandbox-v1" in capabilities
                    and deployment_ready
                    and archive_ready
                ):
                    continue
                allows_new_groups, _ = await host_compute_admission(conn, host["host"])
                if not allows_new_groups:
                    continue
                shape = host["sandbox_runtime"]
                if raw["autoscaler_owned"]:
                    templates.append((str(host["host"]), shape))
                total = host.get("slots_total")
                desired = host.get("slots_desired")
                ceilings = [value for value in (total, desired) if isinstance(value, int)]
                if not ceilings:
                    continue
                free = max(
                    0,
                    min(ceilings)
                    - int(host.get("slots_used") or 0)
                    - active_tests.get(host["host"], 0),
                )
                free_slots += free
                if free:
                    ready_hosts[str(host["host"])] = (shape, free)

            job_rows = await _within_running_turns_cap(
                conn,
                job_rows,
                default=max_running_turns_per_user,
                exceptions=running_turn_exceptions,
                ready_hosts=ready_hosts,
                restores=archive_policy is not None and archive_policy.enabled,
            )
            job_rows.extend(
                await conn.fetch(
                    "SELECT execution_profile, TRUE AS claimable FROM agent_environment_runs WHERE state='queued'",
                )
            )
            jobs = [str(row["execution_profile"]) for row in job_rows if row["claimable"]]
            matchable_jobs = jobs
            if templates:
                matchable_jobs = [
                    job
                    for job in jobs
                    if any(_job_matches_host(job, shape) for _host, shape in templates)
                ]
            matched = _maximum_compatible_jobs(matchable_jobs, list(ready_hosts.values()))

        return {
            "observed_at": observed_at,
            "active_host": None if policy is None else policy["active_host"],
            "runnable_new_group_jobs": len(jobs),
            "backoff_new_group_jobs": len(job_rows) - len(jobs),
            "fresh_effective_free_slots": free_slots,
            "unmatched_new_group_jobs": len(matchable_jobs) - matched,
            "autoscaling_template_hosts": [host for host, _shape in templates],
            "hosts": hosts,
        }
