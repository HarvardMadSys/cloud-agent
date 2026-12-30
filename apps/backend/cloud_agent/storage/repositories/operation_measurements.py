"""The opt-in platform operation measurements an experiment produced.

The table is append-only in practice. A measurement is one root request's
frozen record, and its ``measurement_id`` is what the producing process minted,
so a retry is the same row rather than a second sample: this repository's job is
to make that idempotent and to refuse a same-id write whose contents differ,
because last-write-wins would silently replace a sample with a retry that
disagrees with it.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.event_payloads import flattened_event_payload

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    import asyncpg

    from cloud_agent.domain.operation_measurements import MeasurementWriteResult


#: A measurement's columns but the frozen record they were read from.
_SUMMARY_COLUMNS = """
    measurement_id, interaction_id, profiling_run_id, schema_version,
    owner_id, job_id, thread_id, sandbox_id, host_id, attempt_id, lease_generation,
    operation, request_kind, boundary_version, coverage_scope,
    producer, producer_instance_id,
    duration_us, outcome, collection_complete, end_to_end_complete,
    startup_path, runtime_id, runtime_version, execution_profile,
    observed_at, received_at
"""


class PostgresOperationMeasurementRepository:
    """Store, catalogue and read back the measurements and their experiments.

    One capability rather than two: the same table is written once and read once. The Admin
    routes use the read half, the writers the write half.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def record_operation_measurement(
        self, *, measurement: Mapping[str, Any], run: Mapping[str, Any] | None = None
    ) -> MeasurementWriteResult:
        """Store one frozen measurement, idempotently.

        Args:
            measurement: The record to store. ``measurement_id`` and
                ``payload_hash`` are the identity: a repeat of both is the same
                sample and is accepted without writing a second row, while the
                same id with a different hash is a conflict the caller must
                surface rather than overwrite.
            run: The experiment catalogue entry, when this is the first
                measurement the writer has seen from that run.

        Returns:
            ``"stored"`` when this call inserted the row, ``"duplicate"`` when
            an identical measurement was already there, ``"conflict"`` when the
            measurement id exists with different contents, and
            ``"run_conflict"`` when the experiment id already names a different
            experiment -- different operations, a different target, or another
            configuration version. The last two are refusals to be surfaced,
            never overwritten and never retried; a refused measurement is not
            stored.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            measurement_id = str(measurement["measurement_id"])
            # No row exists to lock yet: serializes the first writers of this immutable id.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                measurement_id,
            )
            existing_hash = await conn.fetchval(
                "SELECT payload_hash FROM agent_operation_measurements WHERE measurement_id = $1",
                measurement_id,
            )
            if existing_hash is not None and existing_hash != str(measurement["payload_hash"]):
                # Before the run catalogue, or a colliding id would leave a phantom run row.
                return "conflict"
            if run is not None:
                # Created first and read second, so two first reporters of one run cannot race
                # the primary key.
                await conn.execute(
                    """
                    INSERT INTO agent_operation_profiling_runs (
                        run_id, operations, target, expires_at, config_version,
                        admission_instances
                    )
                    VALUES ($1, $2::text[], $3::jsonb, $4, $5, $6::jsonb)
                    ON CONFLICT (run_id) DO NOTHING
                    """,
                    str(run["run_id"]),
                    list(run["operations"]),
                    json.dumps(dict(run.get("target") or {})),
                    run["expires_at"],
                    int(run.get("config_version") or 1),
                    json.dumps(list(run.get("admission_instances") or [])),
                )
                # Read without a lock, or every sample of a run would queue on its one row.
                # Nothing compared below changes once written, and a listed admission instance
                # is never altered or removed.
                existing = await conn.fetchrow(
                    """
                    SELECT operations, target, expires_at, config_version,
                           admission_instances
                    FROM agent_operation_profiling_runs
                    WHERE run_id = $1
                    """,
                    str(run["run_id"]),
                )
                if not _same_experiment(existing, run):
                    return "run_conflict"
                merged = _merge_admissions(existing["admission_instances"], run)
                if merged is None:
                    return "run_conflict"
                if merged != json.loads(existing["admission_instances"]):
                    # Read again under the row lock: another writer may have appended since.
                    locked = await conn.fetchval(
                        """
                        SELECT admission_instances
                        FROM agent_operation_profiling_runs
                        WHERE run_id = $1
                        FOR UPDATE
                        """,
                        str(run["run_id"]),
                    )
                    merged = _merge_admissions(locked, run)
                    if merged is None:
                        return "run_conflict"
                    await conn.execute(
                        """
                        UPDATE agent_operation_profiling_runs
                        SET admission_instances = $2::jsonb
                        WHERE run_id = $1
                        """,
                        str(run["run_id"]),
                        json.dumps(merged),
                    )
            inserted = await conn.fetchval(
                """
                INSERT INTO agent_operation_measurements (
                    measurement_id, interaction_id, profiling_run_id, schema_version,
                    owner_id, job_id, thread_id, sandbox_id, host_id,
                    attempt_id, lease_generation,
                    operation, request_kind, boundary_version, coverage_scope,
                    producer, producer_instance_id,
                    duration_us, outcome, collection_complete, end_to_end_complete,
                    startup_path, runtime_id, runtime_version, execution_profile,
                    observed_at, record, payload_hash
                )
                VALUES (
                    $1, $2, $3, $4,
                    $5, $6, $7, $8, $9,
                    $10, $11,
                    $12, $13, $14, $15,
                    $16, $17,
                    $18, $19, $20, $21,
                    $22, $23, $24, $25,
                    $26, $27::jsonb, $28
                )
                ON CONFLICT (measurement_id) DO NOTHING
                RETURNING measurement_id
                """,
                measurement_id,
                str(measurement["interaction_id"]),
                str(measurement["profiling_run_id"]),
                int(measurement["schema_version"]),
                measurement.get("owner_id"),
                measurement.get("job_id"),
                measurement.get("thread_id"),
                measurement.get("sandbox_id"),
                measurement.get("host_id"),
                measurement.get("attempt_id"),
                measurement.get("lease_generation"),
                str(measurement["operation"]),
                str(measurement.get("request_kind") or ""),
                int(measurement["boundary_version"]),
                str(measurement.get("coverage_scope") or ""),
                str(measurement["producer"]),
                str(measurement.get("producer_instance_id") or ""),
                int(measurement["duration_us"]),
                str(measurement["outcome"]),
                bool(measurement["collection_complete"]),
                bool(measurement.get("end_to_end_complete", False)),
                measurement.get("startup_path"),
                measurement.get("runtime_id"),
                measurement.get("runtime_version"),
                measurement.get("execution_profile"),
                measurement["observed_at"],
                json.dumps(dict(measurement["record"])),
                str(measurement["payload_hash"]),
            )
            if inserted is not None:
                # To the second only: each bump locks the run's one row until commit, and a
                # run's samples would otherwise queue on it.
                await conn.execute(
                    """
                    UPDATE agent_operation_profiling_runs
                    SET received_at = NOW()
                    WHERE run_id = $1
                      AND received_at < NOW() - INTERVAL '1 second'
                    """,
                    str(measurement["profiling_run_id"]),
                )
                return "stored"
            return "duplicate"

    async def list_profiling_runs(
        self, *, since: datetime | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return the experiment catalogue, most recent first."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT run_id, operations, target, expires_at, config_version,
                       admission_instances, created_at, received_at
                FROM agent_operation_profiling_runs
                WHERE ($1::timestamptz IS NULL OR received_at >= $1)
                ORDER BY received_at DESC, run_id DESC
                LIMIT $2
                """,
                since,
                limit,
            )
        return [
            {
                **dict(row),
                "target": json.loads(row["target"]),
                "admission_instances": json.loads(row["admission_instances"]),
            }
            for row in rows
        ]

    async def list_operation_measurements(
        self,
        *,
        run_id: str | None = None,
        operations: Sequence[str] | None = None,
        request_kinds: Sequence[str] | None = None,
        coverage_scopes: Sequence[str] | None = None,
        outcome: str | None = None,
        collection_complete: bool | None = None,
        job_id: str | None = None,
        thread_id: str | None = None,
        attempt_id: int | None = None,
        interaction_id: str | None = None,
        after: tuple[datetime, str] | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return one keyset page of measurements, newest first.

        Keyset on ``(received_at, measurement_id)`` rather than ``OFFSET``: a
        new sample arriving mid-page would shift every later row and make an
        offset cursor skip one and repeat another.

        ``attempt_id`` and ``interaction_id`` are the two precise keys the
        Admin surface joins on. They are not interchangeable: an attempt names
        one execution and only startup records carry one, while an interaction
        correlates the list, create and stream-attach requests of one terminal
        open and is the only way to read those three together.
        """
        conditions: list[str] = []
        params: list[Any] = []

        def bind(value: Any) -> str:
            params.append(value)
            return f"${len(params)}"

        for column, value in (
            ("profiling_run_id", run_id),
            ("outcome", outcome),
            ("collection_complete", collection_complete),
            ("job_id", job_id),
            ("thread_id", thread_id),
            ("attempt_id", attempt_id),
            ("interaction_id", interaction_id),
        ):
            if value is not None:
                conditions.append(f"{column} = {bind(value)}")
        for column, values in (
            ("operation", operations),
            ("request_kind", request_kinds),
            ("coverage_scope", coverage_scopes),
        ):
            if values:
                conditions.append(f"{column} = ANY({bind(list(values))}::text[])")
        if after is not None:
            received_at, measurement_id = after
            conditions.append(
                f"(received_at, measurement_id) < ({bind(received_at)}, {bind(measurement_id)})"
            )
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_SUMMARY_COLUMNS}
                FROM agent_operation_measurements
                {where}
                ORDER BY received_at DESC, measurement_id DESC
                LIMIT {bind(limit)}
                """,
                *params,
            )
        return [dict(row) for row in rows]

    async def get_operation_measurement(self, measurement_id: str) -> dict[str, Any] | None:
        """Return one stored measurement with its frozen record, or ``None``."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT {_SUMMARY_COLUMNS}, record, payload_hash
                FROM agent_operation_measurements
                WHERE measurement_id = $1
                """,
                measurement_id,
            )
        if row is None:
            return None
        # One stored before ``MAX_RECORD_DEPTH`` may nest deeper than a response can.
        return {**dict(row), "record": flattened_event_payload(json.loads(row["record"]))}

    async def summarize_operation_measurements(
        self, *, run_id: str, group_by: Sequence[str] | None = None
    ) -> list[dict[str, Any]]:
        """Return counts and percentiles over a whole experiment, not one page.

        Computed in SQL because the page a reader is looking at is not the
        population a percentile is about.
        """
        requested = list(group_by or ())
        unknown = sorted(set(requested) - {*_REQUIRED_GROUPS, *_STARTUP_GROUPS})
        if unknown:
            raise ValueError(f"unknown grouping dimension(s): {', '.join(unknown)}")
        dimensions = [name for name in _REQUIRED_GROUPS if name not in requested] + requested
        dimensions += [name for name in _STARTUP_GROUPS if name not in dimensions]
        selected = ", ".join(dimensions)
        # Percentiles read completed operations whose collection closed every boundary; the
        # counts report everything stored.
        eligible = "FILTER (WHERE collection_complete AND outcome IN ('completed', 'dispatched'))"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {selected},
                       COUNT(*) AS sample_count,
                       COUNT(DISTINCT interaction_id) AS interaction_count,
                       COUNT(*) {eligible} AS eligible_count,
                       COUNT(*) FILTER (WHERE NOT collection_complete) AS incomplete_count,
                       COUNT(*) FILTER (WHERE outcome NOT IN ('completed', 'dispatched'))
                           AS failed_count,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_us)
                           {eligible} AS p50_us,
                       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_us)
                           {eligible} AS p95_us,
                       MIN(duration_us) {eligible} AS min_us,
                       MAX(duration_us) {eligible} AS max_us
                FROM agent_operation_measurements
                WHERE profiling_run_id = $1
                GROUP BY {selected}
                ORDER BY {selected}
                """,
                run_id,
            )
        return [{**dict(row), "group": {name: row[name] for name in dimensions}} for row in rows]


#: The columns that decide whether two samples are comparable at all, so no caller may group
#: them away.
_REQUIRED_GROUPS = (
    "operation",
    "request_kind",
    "boundary_version",
    "coverage_scope",
    "runtime_id",
    "runtime_version",
    "execution_profile",
)

#: Startup paths differ by the work they skipped, so they are always kept apart too.
_STARTUP_GROUPS = ("startup_path",)


def _same_experiment(existing: Any, run: Mapping[str, Any]) -> bool:
    """Whether an incoming manifest describes the experiment already stored.

    ``expires_at`` is the configured absolute expiry, the same in every process, not the time
    a producer has left.
    """
    return (
        sorted(existing["operations"]) == sorted(str(item) for item in run["operations"])
        and json.loads(existing["target"]) == dict(run.get("target") or {})
        and existing["expires_at"] == run["expires_at"]
        and int(existing["config_version"]) == int(run.get("config_version") or 1)
    )


def _merge_admissions(existing: Any, run: Mapping[str, Any]) -> list[Any] | None:
    """Add this writer's admission instance to the manifest, idempotently.

    Each control-plane replica is one instance and reports its own budget. None when a listed
    instance is reported again with another budget.
    """
    merged = list(json.loads(existing))
    by_name = {
        str(item.get("instance")): item
        for item in merged
        if isinstance(item, dict) and item.get("instance")
    }
    for item in run.get("admission_instances") or []:
        if not isinstance(item, dict) or not item.get("instance"):
            continue
        name = str(item["instance"])
        if name in by_name:
            if by_name[name] != item:
                return None
            continue
        merged.append(item)
        by_name[name] = item
    return merged
