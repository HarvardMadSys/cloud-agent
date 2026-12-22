"""The autoscaler's observation of demand and capacity."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING

from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.domain.host_pool import HOST_ONLINE
from cloud_agent.domain.sandbox_group import DeletionState, GroupState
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


#: A waiting turn's execution profile.
_JobDemand = str


#: A host's sandbox runtime, as it reported it.
_HostShape = str | None


_HostCapacity = tuple[_HostShape, int]


def _job_matches_host(execution_profile: _JobDemand, sandbox_runtime: _HostShape) -> bool:
    """Mirror the execution-profile half of a new-group claim."""
    return execution_profile == "trusted-v1" or (
        execution_profile == "untrusted-kata-v1" and sandbox_runtime == KATA_RUNTIME
    )


#: Edges by start node. Each is ``[end, capacity left, index of its reverse edge]``.
_FlowGraph = list[list[list[int]]]


#: The node every waiting turn flows from. The sink is the graph's last node.
_SOURCE = 0


def _matching_graph(
    job_counts: dict[_JobDemand, int], host_counts: dict[_HostShape, int]
) -> _FlowGraph:
    """Link the source to each kind of job, on to the host shapes it fits, and those to the sink."""
    job_types = list(job_counts)
    host_types = list(host_counts)
    job_offset = _SOURCE + 1
    host_offset = job_offset + len(job_types)
    sink = host_offset + len(host_types)
    graph: _FlowGraph = [[] for _ in range(sink + 1)]

    def add_edge(start: int, end: int, capacity: int) -> None:
        graph[start].append([end, capacity, len(graph[end])])
        graph[end].append([start, 0, len(graph[start]) - 1])

    for index, job in enumerate(job_types):
        count = job_counts[job]
        add_edge(_SOURCE, job_offset + index, count)
        for host_index, host in enumerate(host_types):
            if _job_matches_host(job, host):
                add_edge(job_offset + index, host_offset + host_index, count)
    for index, host in enumerate(host_types):
        add_edge(host_offset + index, sink, host_counts[host])
    return graph


def _levels_from_source(graph: _FlowGraph) -> list[int]:
    """Each node's distance from the source over edges with capacity left, -1 if unreachable."""
    level = [-1] * len(graph)
    level[_SOURCE] = 0
    pending = deque([_SOURCE])
    while pending:
        node = pending.popleft()
        for target, capacity, _reverse in graph[node]:
            if capacity > 0 and level[target] < 0:
                level[target] = level[node] + 1
                pending.append(target)
    return level


def _push_along_levels(graph: _FlowGraph, level: list[int], available: int) -> int:
    """Push flow from the source to the sink, one level at a time, until no path is left."""
    sink = len(graph) - 1
    next_edge = [0] * len(graph)

    def send(node: int, available: int) -> int:
        if node == sink:
            return available
        while next_edge[node] < len(graph[node]):
            edge = graph[node][next_edge[node]]
            target, capacity, reverse = edge
            if capacity > 0 and level[target] == level[node] + 1:
                pushed = send(target, min(available, capacity))
                if pushed:
                    edge[1] -= pushed
                    graph[target][reverse][1] += pushed
                    return pushed
            next_edge[node] += 1
        return 0

    total = 0
    while pushed := send(_SOURCE, available):
        total += pushed
    return total


def _maximum_compatible_jobs(jobs: Sequence[_JobDemand], hosts: Sequence[_HostCapacity]) -> int:
    """Return the exact maximum cardinality of the job/host-capacity matching.

    Equal jobs and equal host shapes are aggregated before a small Dinic flow.
    That keeps the graph bounded by compatibility shapes rather than queue
    depth, while retaining the same answer as expanding every free slot into a
    separate host vertex. In particular it handles the constrained/generic
    trap where a greedy pass can waste the only flexible slot.
    """
    job_counts: dict[_JobDemand, int] = {}
    for job in jobs:
        job_counts[job] = job_counts.get(job, 0) + 1
    host_counts: dict[_HostShape, int] = {}
    for shape, capacity in hosts:
        if capacity > 0:
            host_counts[shape] = host_counts.get(shape, 0) + capacity
    if not job_counts or not host_counts:
        return 0

    graph = _matching_graph(job_counts, host_counts)
    total = 0
    while True:
        level = _levels_from_source(graph)
        if level[-1] < 0:
            return total
        total += _push_along_levels(graph, level, sum(job_counts.values()))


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

    An owner's free places go to their waiting turns oldest first, as a claim
    hands them out. A turn whose chat already has a sandbox takes its place
    too, although no new Host is for it, but only when a free slot waits for it
    on one of ``ready_hosts``, the Hosts this observation counts as capacity.
    Turns in claim backoff come after all of those. ``default`` is the
    deployment's cap, which an account's own replaces; with neither, every one
    of ``turns`` is kept. The follow-ups of an owner without a limit use up
    free slots too, as they would when claimed.

    ``ready_hosts`` passed every condition of a claim of a new group, which are
    those of a claim of a retained turn and more, so this errs one way: a Host
    that takes only retained turns (new groups held off it, another Host
    pinned, the deployment before this one) still starts some that took no
    place here. Then an owner has, until such a claim, as many turns too many
    in the demand, and at worst a server is added that they do not need. The
    other error would leave a new chat waiting for a server nobody adds.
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


class AutoscalingMixin(HostPoolBase):
    """Observe the pool for the autoscaler."""

    async def autoscaling_observation(
        self,
        *,
        expected_deployment_sha: str,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
    ) -> dict[str, Any]:
        """Read the durable, content-free signal used by compute autoscaling.

        A retained turn is tied to its existing Host and therefore cannot be
        relieved by adding a CloudLab node. Only a turn a claim would hand out
        now (:func:`runnable_queued_turn`), of a thread with no sandbox
        membership, is demand here. One in claim backoff is not, but it is
        counted apart: the pool is not idle while it waits. While running turns
        are capped, the turns their owner has no place for are in
        neither count, places going to the oldest turns first, those of
        retained chats that a Host counted here can start included (:func:`_within_running_turns_cap`). Capacity is the
        effective claim ceiling (the lower of reported and desired slots), after
        liveness, placement, release/rotation holds, deployment attestation, and
        archive-policy gates have all been applied. Pressure is an exact maximum
        compatibility matching, not queue depth minus an interchangeable slot
        count. The shared topology lock stabilizes bindings, but it deliberately
        remains compatible with claims; repeatable read prevents a claim
        committed between the job and host queries from combining pre-claim
        demand with post-claim capacity into a state that never existed.
        """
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
            templates: list[tuple[str, _HostShape]] = []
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
                shape = (
                    host.get("sandbox_runtime")
                    if isinstance(host.get("sandbox_runtime"), str)
                    else None
                )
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
            jobs: list[_JobDemand] = [
                str(row["execution_profile"]) for row in job_rows if row["claimable"]
            ]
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
