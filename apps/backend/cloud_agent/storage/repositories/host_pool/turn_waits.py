"""What a claim reads of one turn that waits."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.execution import ATTEMPT_ABORTED, QUEUED
from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.domain.host_pool import HOST_DISABLED, HOST_DRAINING
from cloud_agent.domain.sandbox_group import GroupState, sql_list
from cloud_agent.domain.turn_wait import EarlierTurn, WaitingTurn, WaitServer
from cloud_agent.storage._sql.compute_admission import (
    compute_admission,
    host_compute_row,
    provider_refuses,
)
from cloud_agent.storage._sql.environment_runs import env_run_blocks_host
from cloud_agent.storage._sql.host_slots import slots_beside_turns
from cloud_agent.storage._sql.hosts import (
    SILENT_HOST_GROUP_SQL,
    TAKES_NEW_SANDBOXES_SQL,
    host_claim_ceiling,
)
from cloud_agent.storage._sql.jobs import (
    WAITING_FOR_SIGN_IN_SQL,
    first_unfinished_turn,
    release_reason_sql,
    runnable_queued_turn,
)
from cloud_agent.storage._sql.sandbox import (
    restore_claim_due,
    restore_due_at,
    restore_host_due,
)
from cloud_agent.storage._sql.server_names import server_name_sql
from cloud_agent.storage._sql.turn_caps import effective_running_cap
from cloud_agent.storage.repositories.host_pool._common import HostPoolBase
from cloud_agent.storage.repositories.host_pool.autoscaling import _CONTINUABLE_CHAT_SQL
from cloud_agent.storage.repositories.host_pool.runner_pool import (
    _HEARD_FROM_SQL,
    _ISOLATES_SQL,
    _READY_SQL,
    _RUNS_THIS_RELEASE_SQL,
    _WAITING_COLUMNS_SQL,
    _WAITING_TABLES_SQL,
    _archive_requirement,
)

if TYPE_CHECKING:
    from typing import Any

#: How long each statement may take, in seconds.
_READ_TIMEOUT_S = 5

#: The turn ``$1``, its owner under the deployment's cap ``$2``, and its sandbox. A turn whose
#: chat lost its sandbox or its context is failed by a sweep, and none is ever handed out. The
#: queue's alarm keeps a sandbox at its silent host and waits longer after a failed restore, so
#: ``may_move`` and ``next_restore_waits`` ask as a claim does.
_WAITING_TURN_SQL = f"""
    SELECT {_WAITING_COLUMNS_SQL},
           j.state, j.user_id, g.id AS sandbox_id,
           -- A saved sandbox whose restore failed is offered no sooner than its next one is due.
           CASE WHEN j.claim_retry_at IS NOT NULL THEN GREATEST(j.claim_retry_at,
               CASE WHEN g.state = {GroupState.COLD.sql} AND g.restore_attempts > 0
                    THEN {restore_due_at("g.restore_attempts", "g.last_activity_at")} END)
           END AS retry_at,
           COALESCE(j.claim_retry_at > clock_timestamp(), FALSE) AS backing_off,
           {runnable_queued_turn("j", including_backoff=True)}
               AND NOT COALESCE(g.state = {GroupState.LOST.sql} OR m.context_status = 'lost'
                                OR m.native_state = 'lost', FALSE)
               AND (g.id IS NOT NULL OR NOT EXISTS (
                   SELECT 1 FROM agent_jobs parent
                   WHERE parent.id = j.parent_job_id AND parent.state = 'succeeded'
               )) AS runnable,
           ahead.id AS earlier_id, ahead.turn_no AS earlier_turn_no, ahead.state AS earlier_state,
           {effective_running_cap("j.user_id", "$2")} AS turn_limit,
           (SELECT COUNT(*) FROM agent_jobs own
            WHERE own.user_id = j.user_id AND own.state = 'running') AS running_turns,
           EXISTS (SELECT 1 FROM agent_local_accounts account
                   WHERE account.id = j.user_id AND account.max_running_turns IS NOT NULL)
               AS own_limit,
           g.id IS NOT NULL AND NOT (
               g.state IN {sql_list(GroupState.PROVISIONING, GroupState.STARTING, GroupState.RUNNING, GroupState.STOPPED, GroupState.COLD)}
               AND {_CONTINUABLE_CHAT_SQL}
           ) AS sandbox_busy,
           COALESCE({SILENT_HOST_GROUP_SQL}, FALSE) AS may_move,
           COALESCE(g.state = {GroupState.COLD.sql}
                    AND NOT {restore_claim_due("g.restore_attempts", "g.last_activity_at")}, FALSE)
               AS next_restore_waits,
           {WAITING_FOR_SIGN_IN_SQL} AS waits_for_sign_in,
           COALESCE(g.state = {GroupState.RESTORING.sql}
                    AND g.restore_attempt_id = j.current_attempt_id, FALSE) AS restoring,
           -- Kept until the turn ends.
           COALESCE(m.admitted_job_id = j.id, FALSE) AS begun,
           j.cancel_requested AS stopping,
           tried.host_id AS tried_host, tried.reason AS hand_back_reason,
           (SELECT {server_name_sql("h", "h.host")} FROM agent_runner_hosts h
            WHERE h.host = tried.host_id) AS tried_physical_host
    {_WAITING_TABLES_SQL}
    LEFT JOIN LATERAL (
        SELECT earlier_turn.id, earlier_turn.turn_no, earlier_turn.state
        FROM agent_jobs earlier_turn
        WHERE earlier_turn.thread_id = j.thread_id AND earlier_turn.turn_no < j.turn_no
          AND earlier_turn.state IN ('queued', 'running')
          AND {first_unfinished_turn("earlier_turn")}
    ) ahead ON TRUE
    LEFT JOIN LATERAL (
        SELECT a.host_id, CASE WHEN a.status = '{ATTEMPT_ABORTED}'
                               THEN {release_reason_sql("a")} END AS reason
        FROM agent_attempts a WHERE a.job_id = j.id
        ORDER BY a.attempt_no DESC LIMIT 1
    ) tried ON TRUE
    WHERE j.id = $1
"""

#: Whether host ``h`` leaves the next restore to another, because the last one failed there.
_LEAVES_RESTORE_SQL = f"""waiting.cold AND NOT {
    restore_host_due(
        host="h.host",
        last_host="waiting.owner",
        attempts="waiting.restore_attempts",
        failed_at="waiting.last_activity_at",
    )
}"""

#: The hosts, as the turn ``$3`` finds each; only the one that can run it, where there is one. When
#: its sandbox may move from its silent host (``$6``), another host restores it from its checkpoint
#: as if it were cold, and its own goes on with it if it returns.
_ITS_SERVERS_SQL = f"""
    WITH turn AS (
        SELECT {_WAITING_COLUMNS_SQL}, g.restore_attempts, g.last_activity_at
        {_WAITING_TABLES_SQL} WHERE j.id = $3
    ), waiting AS (
        SELECT owner, execution_profile, restore_attempts, last_activity_at,
               CASE WHEN NOT $6::boolean THEN only_host END AS only_host,
               cold OR $6 AS cold, uncontained AND NOT $6 AS uncontained
        FROM turn
    )
    SELECT h.host, {server_name_sql("h", "h.host")} AS physical_host,
           h.broker_url AS sandbox_manager_url, h.status, h.slots_total, h.slots_desired,
           h.slots_used + {slots_beside_turns("h.host")} AS slots_used,
           ({_HEARD_FROM_SQL}) IS TRUE AS heard_from,
           waiting.owner IS NOT NULL OR {_RUNS_THIS_RELEASE_SQL} AS current,
           ({_READY_SQL}) IS TRUE AND NOT EXISTS (
               SELECT 1 FROM agent_environment_runs er
               WHERE er.host = h.host AND {env_run_blocks_host("er")}
           ) AS ready,
           ({_ISOLATES_SQL}) IS TRUE AS isolates,
           -- Its name may be enrolled again: a claim asks only whose container the sandbox names.
           (waiting.cold AND NOT $6 AND NOT waiting.uncontained AND h.host = waiting.owner) IS TRUE
               AS left_behind,
           waiting.owner IS NULL OR (waiting.cold AND NOT ($6 AND h.host = waiting.owner))
               AS needs_new_sandbox,
           {_LEAVES_RESTORE_SQL} AS leaves_restore,
           {TAKES_NEW_SANDBOXES_SQL} AS has_room
    FROM agent_runner_hosts h CROSS JOIN waiting
    WHERE waiting.only_host IS NULL OR h.host = waiting.only_host
    ORDER BY h.host
"""


async def _server(conn: Any, row: Any) -> WaitServer:
    """One host as the turn finds it."""
    removed, heard_from = row["status"] == HOST_DISABLED, row["heard_from"]
    # Nothing is said of the machine of one that is gone or silent.
    compute = await host_compute_row(conn, row["host"]) if heard_from and not removed else None
    admits_new, admits_turns = compute_admission(compute)
    return WaitServer(
        host=row["host"],
        physical_host=row["physical_host"],
        sandbox_manager_url=row["sandbox_manager_url"],
        removed=removed,
        isolates=row["isolates"],
        left_behind=row["left_behind"],
        needs_new_sandbox=row["needs_new_sandbox"],
        leaves_restore=row["leaves_restore"],
        heard_from=heard_from,
        draining=row["status"] == HOST_DRAINING,
        current=row["current"],
        admits_turns=admits_turns,
        admits_new_sandboxes=admits_new,
        provider_refuses=provider_refuses(compute, new_group=row["needs_new_sandbox"]),
        ready=row["ready"],
        has_room=row["has_room"],
        slots_used=row["slots_used"],
        slots=host_claim_ceiling(row["slots_total"], row["slots_desired"]),
    )


class TurnWaitsMixin(HostPoolBase):
    """Read one turn as a claim does, without claiming it."""

    async def waiting_turn(
        self, *, job_id: str, expected_deployment_sha: str, max_running_turns_per_user: int
    ) -> WaitingTurn | None:
        """What a claim reads of this turn, in one snapshot; ``None`` for no such turn.

        Of a queued turn also the hosts that could run it: the one it is bound to, or each that
        may take its sandbox. It takes no lock and names no other owner's turn.
        """
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            row = await conn.fetchrow(
                _WAITING_TURN_SQL, job_id, max_running_turns_per_user, timeout=_READ_TIMEOUT_S
            )
            if row is None:
                return None
            archives_on, archive_revision = await _archive_requirement(conn)
            may_move = row["may_move"] and archives_on
            rows = []
            if row["state"] == QUEUED:
                rows = await conn.fetch(
                    _ITS_SERVERS_SQL,
                    expected_deployment_sha,
                    KATA_RUNTIME,
                    job_id,
                    archives_on,
                    archive_revision,
                    may_move,
                    timeout=_READ_TIMEOUT_S,
                )
            servers = [await _server(conn, one) for one in rows]
        return WaitingTurn(
            state=row["state"],
            user_id=row["user_id"],
            retry_at=row["retry_at"],
            backing_off=row["backing_off"],
            hand_back_reason=row["hand_back_reason"],
            tried_host=row["tried_host"],
            tried_physical_host=row["tried_physical_host"],
            earlier=(
                None
                if row["earlier_id"] is None
                else EarlierTurn(row["earlier_id"], row["earlier_turn_no"], row["earlier_state"])
            ),
            runnable=row["runnable"],
            running_turns=row["running_turns"],
            turn_limit=row["turn_limit"],
            own_limit=row["own_limit"],
            sandbox_id=row["sandbox_id"],
            cold=row["cold"],
            archives_on=archives_on,
            restore_waits=row["next_restore_waits"],
            sandbox_busy=row["sandbox_busy"],
            only_host=None if may_move else row["only_host"],
            servers=servers,
            waits_for_sign_in=row["waits_for_sign_in"],
            restoring=row["restoring"],
            begun=row["begun"],
            stopping=row["stopping"],
        )
