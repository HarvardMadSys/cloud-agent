"""The Admin-owned lifecycle of an operation-measurement experiment.

A Stop is a configuration change: it moves the revision and records the tombstone, and reaches
into no work that already started. It never touches the run's configured ``expires_at``, which
delivery compares an arriving manifest against. The command log is read before the revision, so a
Start whose response was lost is answered again rather than refused on the revision it advanced.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.profiling_control import (
    CONTROL_OUTCOME_APPLIED,
    CONTROL_OUTCOME_REFUSED,
    CONTROL_OUTCOME_REPLAYED,
    CONTROL_REFUSED_ALREADY_ACTIVE,
    CONTROL_REFUSED_ALREADY_FINISHED,
    CONTROL_REFUSED_CONFLICTING_REQUEST,
    CONTROL_REFUSED_STALE_REVISION,
    CONTROL_REFUSED_UNKNOWN_RUN,
    LIFECYCLE_EXPIRED,
    LIFECYCLE_PENDING,
    LIFECYCLE_STOPPED,
    TERMINAL_LIFECYCLES,
    ControlCommandResult,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    import asyncpg


class PostgresProfilingControlRepository:
    """The persisted Admin control state for operation measurement.

    One capability, because what it owns is read and written together:

    * The control row: a per-deployment singleton naming the run that is in force, a monotonically
      increasing ``revision``, and the tombstone of the last stop. A Start or a Stop changes this
      row, and ``revision`` is the order those changes happened in.
    * The command log: one row per accepted Start or Stop, keyed by the administrator's request
      id. A command whose response was lost is retried with the same id and the same action, and
      is answered with the run that was already created rather than a second experiment.

    Two orders must not be confused. ``config_version`` on the run manifest says which immutable
    experiment this is, and never changes for a given run. ``revision`` says which configuration
    was applied last: it advances on every Start and every Stop, including a Stop of an experiment
    that had already expired, and a host compares against it, so a delayed answer cannot undo a
    newer one. Nothing here renews, so there is no renewal sequence.

    There is no per-process state. Sync is allowed to lag, the page reports the configuration
    rather than a consensus, and a process that has not caught up keeps selecting until the
    experiment's own deadline.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def get_control_state(self, *, deployment: str) -> dict[str, Any] | None:
        """Return the deployment's control row, or ``None`` when none exists.

        ``None`` is not "off": it means this deployment has never been
        commanded, which is what the Admin surface reports as "not configured"
        rather than inventing an off state for a row that was never written.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(_CONTROL_SQL, deployment)
        return None if row is None else dict(row)

    async def start_run(
        self,
        *,
        deployment: str,
        request_id: str,
        fingerprint: str,
        expected_revision: int,
        run: Mapping[str, Any],
        actor_id: str | None,
        now: datetime,
    ) -> ControlCommandResult:
        """Create the experiment, move the control row and record the command."""
        async with self._pool.acquire() as conn, conn.transaction():
            answered = await _begin_command(
                conn,
                deployment=deployment,
                request_id=request_id,
                action="start",
                fingerprint=fingerprint,
            )
            if answered is not None:
                return answered
            control = await _lock_control(conn, deployment=deployment)
            if control is None:
                return _NO_CONTROL_ROW
            if control["desired_state"] == "on" and control["current_run_id"]:
                return _refuse(
                    CONTROL_REFUSED_ALREADY_ACTIVE,
                    revision=int(control["revision"]),
                    run_id=str(control["current_run_id"]),
                    detail="another experiment is active; stop it first",
                )
            if int(control["revision"]) != int(expected_revision):
                return _refuse(
                    CONTROL_REFUSED_STALE_REVISION,
                    revision=int(control["revision"]),
                    detail=(
                        f"expected revision {expected_revision}, "
                        f"deployment is on {control['revision']}"
                    ),
                )
            revision = int(control["revision"]) + 1
            await _insert_run(
                conn,
                run=run,
                deployment=deployment,
                revision=revision,
                actor_id=actor_id,
                now=now,
            )
            # Not an update: the row locked may be the shared fallback.
            await conn.execute(
                """
                INSERT INTO agent_operation_profiling_control (
                    deployment, revision, desired_state, current_run_id,
                    updated_at, updated_by
                )
                VALUES ($1, $2, 'on', $3, $4, $5)
                ON CONFLICT (deployment) DO UPDATE
                SET revision = EXCLUDED.revision,
                    desired_state = EXCLUDED.desired_state,
                    current_run_id = EXCLUDED.current_run_id,
                    updated_at = EXCLUDED.updated_at,
                    updated_by = EXCLUDED.updated_by
                """,
                deployment,
                revision,
                str(run["run_id"]),
                now,
                actor_id,
            )
            await _record_command(
                conn,
                deployment=deployment,
                request_id=request_id,
                action="start",
                fingerprint=fingerprint,
                revision=revision,
                run_id=str(run["run_id"]),
                actor_id=actor_id,
            )
            return ControlCommandResult(
                kind=CONTROL_OUTCOME_APPLIED,
                revision=revision,
                run_id=str(run["run_id"]),
            )

    async def stop_run(
        self,
        *,
        deployment: str,
        request_id: str,
        fingerprint: str,
        run_id: str,
        actor_id: str | None,
        now: datetime,
        reason: str,
    ) -> ControlCommandResult:
        """Stop the named run, or explain why it is not the run to stop."""
        async with self._pool.acquire() as conn, conn.transaction():
            answered = await _begin_command(
                conn,
                deployment=deployment,
                request_id=request_id,
                action="stop",
                fingerprint=fingerprint,
            )
            if answered is not None:
                return answered
            control = await _lock_control(conn, deployment=deployment)
            if control is None:
                return _NO_CONTROL_ROW
            if control["current_run_id"] is None:
                # Without moving the revision, or a double click makes a later Start stale.
                return ControlCommandResult(
                    kind=CONTROL_OUTCOME_REPLAYED,
                    revision=int(control["revision"]),
                    run_id=None,
                )
            if str(control["current_run_id"]) != run_id:
                # A page left open on the previous experiment must not stop its replacement.
                return _refuse(
                    CONTROL_REFUSED_ALREADY_FINISHED,
                    revision=int(control["revision"]),
                    run_id=str(control["current_run_id"]),
                    detail="that experiment is not the one in force",
                )

            revision = int(control["revision"]) + 1
            await conn.execute(
                """
                UPDATE agent_operation_profiling_runs
                SET lifecycle = $2, stopped_at = $3, stop_reason = $4
                WHERE run_id = $1
                """,
                run_id,
                LIFECYCLE_STOPPED,
                now,
                reason,
            )
            await conn.execute(
                """
                UPDATE agent_operation_profiling_control
                SET revision = $2,
                    desired_state = 'off',
                    current_run_id = NULL,
                    updated_at = $3,
                    updated_by = $4,
                    last_stop_revision = $2,
                    last_stopped_at = $3,
                    last_stopped_run_id = $5
                WHERE deployment = $1
                """,
                deployment,
                revision,
                now,
                actor_id,
                run_id,
            )
            await _record_command(
                conn,
                deployment=deployment,
                request_id=request_id,
                action="stop",
                fingerprint=fingerprint,
                revision=revision,
                run_id=run_id,
                actor_id=actor_id,
            )
            return ControlCommandResult(
                kind=CONTROL_OUTCOME_APPLIED,
                revision=revision,
                run_id=run_id,
                reason=reason,
            )

    async def expire_run(
        self, *, deployment: str, run_id: str, now: datetime
    ) -> ControlCommandResult:
        """Land the terminal state of a run whose deadline has passed."""
        async with self._pool.acquire() as conn, conn.transaction():
            control = await _lock_control(conn, deployment=deployment)
            if control is None:
                return _NO_CONTROL_ROW
            row = await conn.fetchrow(
                """
                SELECT run_id, lifecycle, expires_at
                FROM agent_operation_profiling_runs
                WHERE run_id = $1
                """,
                run_id,
            )
            if row is None:
                return _refuse(
                    CONTROL_REFUSED_UNKNOWN_RUN,
                    revision=int(control["revision"]),
                    detail="no such experiment",
                )
            if str(row["lifecycle"] or "") in TERMINAL_LIFECYCLES:
                # Recorded already, so the revision does not advance.
                return ControlCommandResult(
                    kind=CONTROL_OUTCOME_REPLAYED,
                    revision=int(control["revision"]),
                    run_id=run_id,
                )
            revision = int(control["revision"]) + 1
            await conn.execute(
                """
                UPDATE agent_operation_profiling_runs
                SET lifecycle = $2, stopped_at = COALESCE(stopped_at, $3),
                    stop_reason = COALESCE(stop_reason, 'expired')
                WHERE run_id = $1
                """,
                run_id,
                LIFECYCLE_EXPIRED,
                now,
            )
            if str(control["current_run_id"] or "") == run_id:
                await conn.execute(
                    """
                    UPDATE agent_operation_profiling_control
                    SET revision = $2,
                        desired_state = 'off',
                        current_run_id = NULL,
                        updated_at = $3,
                        last_stop_revision = $2,
                        last_stopped_at = $3,
                        last_stopped_run_id = $4
                    WHERE deployment = $1
                    """,
                    deployment,
                    revision,
                    now,
                    run_id,
                )
            return ControlCommandResult(
                kind=CONTROL_OUTCOME_APPLIED,
                revision=revision,
                run_id=run_id,
                reason="expired",
            )

    async def count_stored_measurements(self, *, run_id: str) -> int:
        """Return how many frozen records this experiment actually stored."""
        async with self._pool.acquire() as conn:
            return int(
                await conn.fetchval(
                    """
                    SELECT SUM(stored_count) FROM agent_operation_measurement_counts
                    WHERE profiling_run_id = $1
                    """,
                    run_id,
                )
                or 0
            )

    async def get_run(self, *, run_id: str) -> dict[str, Any] | None:
        """Return one experiment manifest with its lifecycle, or ``None``."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {_RUN_COLUMNS} FROM agent_operation_profiling_runs WHERE run_id = $1",
                run_id,
            )
        return _run_detail_row(row) if row is not None else None


_RUN_COLUMNS = """
    run_id, operations, target, expires_at, config_version, admission_instances,
    created_at, received_at, source, lifecycle, created_by, control_revision,
    started_at, stopped_at, stop_reason, deployment
"""

#: A deployment's control row. The fallback row the migration seeds under the empty name answers
#: until a deployment's first Start writes its own.
_CONTROL_SQL = """
    SELECT deployment, revision, desired_state, current_run_id, updated_at, updated_by,
           last_stop_revision, last_stopped_at, last_stopped_run_id
    FROM agent_operation_profiling_control
    WHERE deployment IN ($1, '')
    ORDER BY deployment DESC LIMIT 1
"""

_NO_CONTROL_ROW = ControlCommandResult(
    kind=CONTROL_OUTCOME_REFUSED,
    revision=0,
    reason=CONTROL_REFUSED_UNKNOWN_RUN,
    detail="this deployment has no profiling control row",
)


def _run_detail_row(row: Any) -> dict[str, Any]:
    """Return one experiment manifest with its lifecycle as plain data."""
    return {
        **dict(row),
        "target": json.loads(row["target"]),
        "admission_instances": json.loads(row["admission_instances"]),
    }


async def _lock_control(conn: Any, *, deployment: str) -> Any:
    """Lock and return the row :data:`_CONTROL_SQL` answers with, or ``None``."""
    return await conn.fetchrow(_CONTROL_SQL + " FOR UPDATE", deployment)


async def _insert_run(
    conn: Any,
    *,
    run: Mapping[str, Any],
    deployment: str,
    revision: int,
    actor_id: str | None,
    now: Any,
) -> None:
    """Write the immutable manifest of a new run; the server generates its id per command."""
    await conn.execute(
        """
        INSERT INTO agent_operation_profiling_runs (
            run_id, operations, target, expires_at, config_version,
            admission_instances, created_at, received_at, source,
            lifecycle, created_by, control_revision, started_at, deployment
        )
        VALUES ($1, $2::text[], $3::jsonb, $4, $5, $6::jsonb, $7, $7, 'admin',
                $8, $9, $10, $7, $11)
        """,
        str(run["run_id"]),
        list(run["operations"]),
        json.dumps(dict(run.get("target") or {})),
        run["expires_at"],
        int(run.get("config_version") or 1),
        json.dumps(list(run.get("admission_instances") or [])),
        now,
        LIFECYCLE_PENDING,
        actor_id,
        revision,
        deployment,
    )


async def _begin_command(
    conn: Any, *, deployment: str, request_id: str, action: str, fingerprint: str
) -> ControlCommandResult | None:
    """Serialize the deployment's commands, and answer one that was already applied.

    The advisory lock comes before the control row's: without it two commands could both miss the
    log and the loser would raise a unique violation.
    """
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1, 1))", f"profiling-control:{deployment}"
    )
    applied = await conn.fetchrow(
        """
        SELECT action, fingerprint, revision, run_id FROM agent_operation_profiling_commands
        WHERE deployment = $1 AND request_id = $2
        """,
        deployment,
        request_id,
    )
    if applied is None:
        return None
    if applied["fingerprint"] != fingerprint or applied["action"] != action:
        control = await conn.fetchrow(_CONTROL_SQL, deployment)
        return _refuse(
            CONTROL_REFUSED_CONFLICTING_REQUEST,
            revision=int(control["revision"]),
            detail="this request id was used for a different command",
        )
    return ControlCommandResult(
        kind=CONTROL_OUTCOME_REPLAYED,
        revision=int(applied["revision"]),
        run_id=applied["run_id"],
    )


async def _record_command(
    conn: Any,
    *,
    deployment: str,
    request_id: str,
    action: str,
    fingerprint: str,
    revision: int,
    run_id: str | None,
    actor_id: str | None,
) -> None:
    """Record an accepted command so a retry is answered instead of re-applied."""
    await conn.execute(
        """
        INSERT INTO agent_operation_profiling_commands (
            deployment, request_id, action, fingerprint, revision, run_id,
            status, result, actor_id
        )
        VALUES ($1, $2, $3, $4, $5, $6, 'applied', $7::jsonb, $8)
        ON CONFLICT (deployment, request_id) DO NOTHING
        """,
        deployment,
        request_id,
        action,
        fingerprint,
        int(revision),
        run_id,
        json.dumps({"revision": int(revision), "run_id": run_id}),
        actor_id,
    )


def _refuse(
    reason: str,
    *,
    revision: int,
    detail: str,
    run_id: str | None = None,
) -> ControlCommandResult:
    """Return a refusal that still states the revision the deployment is on."""
    return ControlCommandResult(
        kind=CONTROL_OUTCOME_REFUSED,
        revision=int(revision),
        run_id=run_id,
        reason=reason,
        detail=detail,
    )
