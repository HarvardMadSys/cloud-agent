"""The autoscaler's observation of demand and capacity."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.domain.host_pool import HOST_ONLINE
from cloud_agent.domain.sandbox_group import GroupState
from cloud_agent.sandbox_archive.sandbox_archive_credentials import stored_archive_policy
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS
from cloud_agent.storage._sql.compute_admission import host_compute_admission, lock_compute_topology
from cloud_agent.storage._sql.environment_runs import (
    env_run_blocks_host,
)
from cloud_agent.storage._sql.host_slots import SLOTS_BESIDE_TURNS_SQL
from cloud_agent.storage._sql.hosts import (
    HOST_CAPACITY_COLUMNS,
    HOST_COLUMNS,
    RETAINED_GROUP_SQL,
    UNDELETED_GROUP_SQL,
)
from cloud_agent.storage._sql.jobs import runnable_queued_turn
from cloud_agent.storage._sql.sandbox import restore_claim_due, restore_failures
from cloud_agent.storage._sql.turn_caps import running_places
from cloud_agent.storage.repositories.host_pool._common import HostPoolBase
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError
from cloud_agent_shared.sandbox_restore import RESTORE_ALERT_FAILURES

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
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


def _placeable(turns: Sequence[tuple[str, str | None]], hosts: Mapping[str, _HostCapacity]) -> int:
    """How many ``turns`` the free slots of ``hosts`` hold at once, none on the Host it left.

    Each turn is its execution profile and the Host that may not run it, if any. Hall's theorem
    gives the exact number: the fewest that hold when, for each such Host, those of the turns it
    cannot run have only the slots of the others.
    """

    def most(some: Sequence[tuple[str, str | None]], without: str | None = None) -> int:
        slots = [capacity for host, capacity in hosts.items() if host != without]
        return _maximum_compatible_jobs([profile for profile, _left in some], slots)

    fewest = most(turns)
    for host in {left for _profile, left in turns if left is not None} & hosts.keys():
        barred = [
            (profile, left)
            for profile, left in turns
            if left == host or not _job_matches_host(profile, hosts[host][0])
        ]
        fewest = min(fewest, len(turns) - len(barred) + most(barred, without=host))
    return fewest


#: Whether chat ``m`` of group ``g`` can go on once a claim takes its turn.
_CONTINUABLE_CHAT_SQL = f"""m.fork_operation_id IS NULL
      AND m.context_status <> 'lost' AND m.native_state <> 'lost'
      AND g.stop_requested_at IS NULL AND {UNDELETED_GROUP_SQL}"""

#: The runnable queued turns, of these owners, of chats whose sandbox a Host holds, with that
#: Host. Parameter: the owners.
_RETAINED_TURNS_SQL = f"""
    SELECT j.user_id, j.created_at, j.id, t.execution_profile, g.host
    FROM agent_jobs j
    JOIN agent_threads t ON t.id = j.thread_id
    JOIN agent_thread_sandbox_memberships m ON m.thread_id = j.thread_id
    JOIN agent_sandboxes g ON g.id = m.sandbox_id
    WHERE {runnable_queued_turn("j")}
      AND j.user_id = ANY($1::text[])
      AND {_CONTINUABLE_CHAT_SQL}
      AND g.state IN (
          {GroupState.PROVISIONING.sql}, {GroupState.STARTING.sql},
          {GroupState.RUNNING.sql}, {GroupState.STOPPED.sql}
      )
"""

#: The queued turns of chats whose sandbox waits in its checkpoint. Like a new chat, each needs
#: a Host that takes a new sandbox. ``claimable`` once its next restore is due. ``left_host``
#: still names the sandbox's container, so it does not restore it.
_RESTORABLE_TURNS_SQL = f"""
    SELECT j.user_id, j.created_at, j.id, t.execution_profile,
           {runnable_queued_turn("j")}
           AND {restore_claim_due("g.restore_attempts", "g.last_activity_at")} AS claimable,
           g.id AS sandbox_id, CASE WHEN g.container_id IS NOT NULL THEN g.host END AS left_host,
           {restore_failures("g")} >= {RESTORE_ALERT_FAILURES} AS failing
    FROM agent_sandboxes g
    JOIN agent_thread_sandbox_memberships m ON m.sandbox_id = g.id
    JOIN agent_threads t ON t.id = m.thread_id
    JOIN agent_jobs j ON j.thread_id = t.id
    WHERE g.state = {GroupState.COLD.sql} AND g.restore_checkpoint_id IS NOT NULL
      AND {runnable_queued_turn("j", including_backoff=True)}
      AND {_CONTINUABLE_CHAT_SQL}
"""


def _slot_ceiling(host: Mapping[str, Any]) -> int:
    """The slots a claim lets ``host`` fill; none before it reports them."""
    ceilings = [host.get("slots_total"), host.get("slots_desired")]
    limits = [value for value in ceilings if isinstance(value, int)]
    return max(0, min(limits)) if limits else 0


def _free_slots(host: Mapping[str, Any], beside_turns: int) -> int:
    """The slots ``host`` has free after its turns and what else holds slots; none before it reports them."""
    return max(0, _slot_ceiling(host) - int(host.get("slots_used") or 0) - beside_turns)


def _take_slot(turn: Any, free: dict[str, _HostCapacity], hosts: Iterable[str]) -> bool:
    """Give ``turn`` a free slot of the first of ``hosts`` that has one and may run it."""
    for host in hosts:
        shape, slots = free.get(host, (None, 0))
        if slots > 0 and _job_matches_host(turn["execution_profile"], shape):
            free[host] = (shape, slots - 1)
            return True
    return False


async def _within_running_turns_cap(
    conn: Any,
    turns: Sequence[Any],
    *,
    default: int,
    exceptions: bool,
    free_hosts: dict[str, _HostCapacity],
) -> list[Any]:
    """Those of the waiting ``turns`` that their owner's cap on running turns lets start.

    An owner's free places go to their waiting turns oldest first, as a claim hands them out,
    turns in claim backoff last. A turn whose sandbox a Host holds takes its place too, but
    only when ``free_hosts`` has a free slot of that Host for it. ``default`` is the deployment's
    cap, which an account's own replaces; with neither, every turn is kept.

    ``free_hosts`` passed every condition of a claim of a new group but the room for its
    sandbox, more than a retained turn needs, so this errs toward adding a server nobody
    needs, never toward leaving a new chat waiting for one nobody adds.
    """
    if not (default or exceptions) or not turns:
        return list(turns)
    owners = list({row["user_id"] for row in turns})
    places = await running_places(conn, owners, default=default)
    retained = await conn.fetch(_RETAINED_TURNS_SQL, owners)
    waiting = [(False, row["created_at"], row["id"], True, row) for row in retained]
    waiting += [(not row["claimable"], row["created_at"], row["id"], False, row) for row in turns]
    free = dict(free_hosts)
    kept: list[Any] = []
    for _backoff, _created_at, _id, has_sandbox, turn in sorted(waiting, key=lambda w: w[:3]):
        left = places[turn["user_id"]]
        if left == 0:
            continue
        if has_sandbox and not _take_slot(turn, free, [turn["host"]]):
            continue
        if left is not None:
            places[turn["user_id"]] = left - 1
        if not has_sandbox:
            kept.append(turn)
    return kept


def _one_per_sandbox(turns: Sequence[Any]) -> list[Any]:
    """``turns`` with one for each sandbox to restore, however many of its chats wait."""
    seen: set[str] = set()
    kept: list[Any] = []
    for turn in sorted(turns, key=lambda turn: not turn["claimable"]):
        sandbox = turn.get("sandbox_id")
        if sandbox is None or sandbox not in seen:
            kept.append(turn)
        if sandbox is not None:
            seen.add(sandbox)
    return kept


def _demand(
    turns: Sequence[Any],
    tests: Sequence[Any],
    templates: Sequence[tuple[str, str | None]],
    *,
    ready: dict[str, _HostCapacity],
    full: dict[str, _HostCapacity],
) -> dict[str, int]:
    """The counts of ``autoscaling_observation`` for the ``turns`` and environment ``tests``."""
    on_full = [_take_slot(test, full, list(full)) for test in tests]
    on_full_hosts = sum(on_full)
    turns = _one_per_sandbox(turns)
    due = [turn for turn in turns if turn["claimable"]]
    repeated = [turn for turn in turns if turn.get("failing")]
    repeated_due = sum(bool(turn["claimable"]) for turn in repeated)
    matchable = [
        (str(turn["execution_profile"]), turn.get("left_host"))
        for turn in [*due, *tests]
        if not templates
        or any(_job_matches_host(turn["execution_profile"], shape) for _host, shape in templates)
    ]
    matched = on_full_hosts + _placeable(matchable, ready)
    # Whatever the templates are: these take the free slots a new chat would start on.
    for_ready = [*due, *(test for test, taken in zip(tests, on_full, strict=True) if not taken)]
    placeable = [(str(turn["execution_profile"]), turn.get("left_host")) for turn in for_ready]
    return {
        "placeable_new_group_jobs": _placeable(placeable, ready),
        "runnable_new_group_jobs": len(due) - repeated_due + len(tests),
        "backoff_new_group_jobs": len(turns) - len(due) - (len(repeated) - repeated_due),
        "repeated_restores": len(repeated),
        "unmatched_new_group_jobs": max(0, len(matchable) - matched),
    }


class AutoscalingMixin(HostPoolBase):
    """Observe the pool for the autoscaler."""

    async def autoscaling_observation(
        self,
        *,
        expected_deployment_sha: str,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
    ) -> dict[str, Any]:
        """Observe new-group demand and capacity without claiming work.

        The queue count deliberately excludes jobs whose thread already owns
        a retained sandbox: another machine cannot serve those turns. Free
        slots include only fresh, enrolled hosts that may create a new group
        under the same durable compute fences as the claim path. Unmatched
        demand is the exact capability/profile matching against those slots;
        once an owned fresh template exists, work that no such template can
        run is omitted from scale-up pressure. No job identifiers or job
        requirements leave this projection. The result also carries raw host
        telemetry for conservative per-host slot sizing; callers must not
        treat a stale sample as evidence for an increase.

        A turn in claim backoff is not in the queue count either: no claim
        hands it out until the backoff ends. ``backoff_new_group_jobs`` counts
        those apart, because the pool is not idle while one waits.

        A sandbox to restore counts once, however many of its chats wait, and not
        against the slots of the host whose container it still names. Restores that
        failed several times in a row are left out of both counts, since they may be
        retried for ever: ``repeated_restores`` counts them, and each host's the ones
        it runs now. They are still unmatched demand when due.

        ``held_sandboxes`` of a host of the pool is whether a turn got as far as a sandbox
        there since the host's server joined the pool: it finished, or its runner reported
        the sandbox's context. A turn that was handed back before that does not count.

        With ``max_running_turns_per_user`` above zero, or while
        ``running_turn_exceptions`` says an account may have a cap of its own,
        each owner's waiting turns count, in either number, only up to the
        places the owner's cap leaves them: another host could not start the
        rest. Places go to the oldest turns first, including those of chats
        with a sandbox that a host could start now. The caller reads the first
        from the ``turns.max_running_per_user`` setting.

        ``fresh_effective_slots`` is what the hosts behind the free slots hold in all,
        used or free: with the free slots it says how much of the pool is taken.
        ``placeable_new_group_jobs`` is how many of the waiting turns and tests those free
        slots hold at once, so how many of them are as good as taken.

        Capacity is the effective claim ceiling (the lower of reported and
        desired slots), after liveness, placement, release and rotation holds,
        deployment attestation and archive-policy gates have all been applied.
        The shared topology lock stabilizes bindings but stays compatible with
        claims; repeatable read keeps a claim committed between the job and
        host queries from combining pre-claim demand with post-claim capacity
        into a state that never existed.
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
                        WHERE g.host=h.host AND {RETAINED_GROUP_SQL})
                           AS retained_groups,
                       (SELECT COUNT(*) FROM agent_sandboxes g
                        WHERE g.host=h.host AND g.state = {GroupState.RESTORING.sql}
                          AND {restore_failures("g")} >= {RESTORE_ALERT_FAILURES})
                           AS repeated_restores,
                       -- Asked for members only: it would read every attempt of another host.
                       CASE WHEN am.allocation_id IS NOT NULL THEN EXISTS (
                           SELECT 1 FROM agent_attempts a
                           WHERE a.host_id=h.host AND a.started_at >= am.created_at
                             AND (a.status = 'finished' OR a.context_status IS NOT NULL))
                       ELSE FALSE END AS held_sandboxes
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
            #: Those without room for a new sandbox. They run their own chats, and environment
            #: tests, which do not look at the storage reserve.
            full_hosts: dict[str, _HostCapacity] = {}
            templates: list[tuple[str, str | None]] = []
            free_slots = 0
            #: The slot ceilings of the Hosts that take new groups, free or not.
            slots = 0
            beside_turns = {
                row["host"]: int(row["count"]) for row in await conn.fetch(SLOTS_BESIDE_TURNS_SQL)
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
                host["repeated_restores"] = int(raw["repeated_restores"])
                host["held_sandboxes"] = bool(raw["held_sandboxes"])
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
                free = _free_slots(host, beside_turns.get(host["host"], 0))
                if not host.get("new_sandbox_error"):
                    slots += _slot_ceiling(host)
                if free and host.get("new_sandbox_error"):
                    full_hosts[str(host["host"])] = (shape, free)
                elif free:
                    free_slots += free
                    ready_hosts[str(host["host"])] = (shape, free)

            if archive_policy is not None and archive_policy.enabled:
                job_rows = [*job_rows, *await conn.fetch(_RESTORABLE_TURNS_SQL)]
            job_rows = await _within_running_turns_cap(
                conn,
                job_rows,
                default=max_running_turns_per_user,
                exceptions=running_turn_exceptions,
                free_hosts={**ready_hosts, **full_hosts},
            )
            test_rows = await conn.fetch(
                "SELECT execution_profile, TRUE AS claimable FROM agent_environment_runs WHERE state='queued'",
            )

        return {
            "observed_at": observed_at,
            "active_host": None if policy is None else policy["active_host"],
            "fresh_effective_slots": slots,
            "fresh_effective_free_slots": free_slots,
            **_demand(job_rows, test_rows, templates, ready=ready_hosts, full=full_hosts),
            "autoscaling_template_hosts": [host for host, _shape in templates],
            "hosts": hosts,
        }
