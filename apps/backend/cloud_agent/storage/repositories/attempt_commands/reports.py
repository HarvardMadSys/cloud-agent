"""What a running attempt reports: events, continuity, resources and turn summaries."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Literal, override

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.ports.attempt_commands import AppendedEvents, AttemptCommands
from cloud_agent.ports.change_wakes import OwnerChange
from cloud_agent.storage._sql.event_batches import append_attempt_events
from cloud_agent.storage._sql.events import mirrors_answer
from cloud_agent.storage._sql.fences import leased_attempt_sql, lock_live_attempt
from cloud_agent.storage._sql.ledger import carries_model_usage
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.trajectory_events import record_member_window, record_resources
from cloud_agent.storage.deadlocks import retry_deadlock_victim
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.ports.attempt_commands import TurnSummaryWrite


#: What the ordering rules decide before anything is written.
TurnSummaryDecision = Literal["accept", "duplicate", "conflict"]


class ReportsMixin(AttemptCommandsBase, AttemptCommands):
    """Record what a running attempt reports."""

    @override
    async def append_event(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        event_type: str,
        payload: dict[str, Any] | None = None,
        event_seq: int | None = None,
    ) -> int | None:
        event = ReportedEvent.now(event_type, payload)._replace(event_seq=event_seq)
        stored = await retry_deadlock_victim(
            "append_event",
            lambda: self._append_events(
                attempt_id=attempt_id,
                lease_generation=lease_generation,
                events=(event,),
            ),
        )
        return None if stored is None else stored.event_ids[0]

    @override
    async def append_events(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        events: Sequence[ReportedEvent],
    ) -> AppendedEvents | None:
        return await retry_deadlock_victim(
            "append_events",
            lambda: self._append_events(
                attempt_id=attempt_id, lease_generation=lease_generation, events=events
            ),
        )

    async def _append_events(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        events: Sequence[ReportedEvent],
    ) -> AppendedEvents | None:
        """Append events in one transaction of their own, and read whether to stop.

        The job's flag is a plain read in that transaction, so it adds nothing to the lock
        order. It also names the owner and conversation the wake-up after the commit is for.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            event_ids = await append_attempt_events(
                conn,
                attempt_id=attempt_id,
                lease_generation=lease_generation,
                events=events,
            )
            if event_ids is None:
                return None
            job = await conn.fetchrow(
                "SELECT j.id, j.user_id, j.thread_id, j.cancel_requested FROM agent_attempts a "
                "JOIN agent_jobs j ON j.id = a.job_id WHERE a.id = $1",
                attempt_id,
            )
            if job is None:
                # Before the commit: events whose streams are never woken must not be stored.
                raise RuntimeError(f"attempt {attempt_id} has no job after its fenced append")
        # Told after the commit, so the upload never holds Postgres's notify lock.
        owner_changes = []
        if any(carries_model_usage(event.event_type, event.payload) for event in events):
            owner_changes.append(OwnerChange(job["user_id"], "usage", job["id"]))
        if any(mirrors_answer(event.event_type, event.payload) for event in events):
            owner_changes.append(OwnerChange(job["user_id"], "thread", job["thread_id"]))
        await self._wakes.committed(job_events=(job["id"],), owner_changes=owner_changes)
        return AppendedEvents(event_ids=event_ids, cancel_requested=bool(job["cancel_requested"]))

    @override
    async def record_continuity_mode(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        mode: str | None,
        context_status: str | None = None,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_live_attempt(conn, attempt_id, lease_generation):
                return False
            return bool(
                await conn.fetchval(
                    f"""
                    UPDATE agent_attempts
                    SET continuity_mode = COALESCE($3, continuity_mode),
                        context_status = COALESCE($4, context_status)
                    WHERE {leased_attempt_sql("$1", "$2", alias="")}
                    RETURNING id
                    """,
                    attempt_id,
                    lease_generation,
                    mode,
                    context_status,
                )
            )

    @override
    async def record_attempt_resources(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        rollup: dict[str, Any],
    ) -> bool:
        tool_calls = rollup.get("tool_calls") or []
        processes = rollup.get("processes") or []
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_live_attempt(conn, attempt_id, lease_generation):
                return False
            recorded = bool(
                await conn.fetchval(
                    f"""
                    WITH live AS (
                        SELECT id, job_id
                        FROM agent_attempts
                        WHERE {leased_attempt_sql("$1", "$2", alias="")}
                    )
                    INSERT INTO agent_attempt_resources (
                        attempt_id, job_id, cpu_usec, mem_peak_bytes, mem_avg_bytes,
                        io_read_bytes, io_write_bytes, net_rx_bytes, net_tx_bytes,
                        sample_count, coverage, sampler_version, tool_calls_truncated,
                        tool_time_ms, process_observer, process_observation_complete,
                        process_events_lost, processes_truncated
                    )
                    SELECT live.id, live.job_id, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12,
                           $13, $14, $15, $16, $17, $18
                    FROM live
                    ON CONFLICT (attempt_id) DO UPDATE SET
                        cpu_usec = EXCLUDED.cpu_usec,
                        mem_peak_bytes = EXCLUDED.mem_peak_bytes,
                        mem_avg_bytes = EXCLUDED.mem_avg_bytes,
                        io_read_bytes = EXCLUDED.io_read_bytes,
                        io_write_bytes = EXCLUDED.io_write_bytes,
                        net_rx_bytes = EXCLUDED.net_rx_bytes,
                        net_tx_bytes = EXCLUDED.net_tx_bytes,
                        sample_count = EXCLUDED.sample_count,
                        coverage = EXCLUDED.coverage,
                        sampler_version = EXCLUDED.sampler_version,
                        tool_calls_truncated = EXCLUDED.tool_calls_truncated,
                        tool_time_ms = EXCLUDED.tool_time_ms,
                        process_observer = EXCLUDED.process_observer,
                        process_observation_complete = EXCLUDED.process_observation_complete,
                        process_events_lost = EXCLUDED.process_events_lost,
                        processes_truncated = EXCLUDED.processes_truncated
                    RETURNING attempt_id
                    """,
                    attempt_id,
                    lease_generation,
                    rollup.get("cpu_usec"),
                    rollup.get("mem_peak_bytes"),
                    rollup.get("mem_avg_bytes"),
                    rollup.get("io_read_bytes"),
                    rollup.get("io_write_bytes"),
                    rollup.get("net_rx_bytes"),
                    rollup.get("net_tx_bytes"),
                    int(rollup.get("sample_count") or 0),
                    float(rollup.get("coverage") or 0.0),
                    str(rollup.get("sampler_version") or "unknown"),
                    bool(rollup.get("tool_calls_truncated")),
                    rollup.get("tool_time_ms"),
                    rollup.get("process_observer"),
                    bool(rollup.get("process_observation_complete")),
                    int(rollup.get("process_events_lost") or 0),
                    bool(rollup.get("processes_truncated")),
                )
            )
            if not recorded:
                return False
            await conn.execute(
                "DELETE FROM agent_tool_call_resources WHERE attempt_id = $1",
                attempt_id,
            )
            if tool_calls:
                await conn.executemany(
                    """
                    INSERT INTO agent_tool_call_resources (
                        attempt_id, call_seq, tool_use_id, tool_name, timing_source,
                        started_at, duration_ms, sample_count, overlap_n, measured_span_ms,
                        cpu_usec_exclusive, cpu_usec_shared,
                        mem_peak_exclusive_bytes, mem_peak_shared_bytes, process_count,
                        process_cpu_usec, process_mem_peak_bytes,
                        process_io_read_bytes, process_io_write_bytes,
                        process_resources_partial
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14,
                            $15, $16, $17, $18, $19, $20)
                    """,
                    [
                        (
                            attempt_id,
                            int(call["call_seq"]),
                            str(call["tool_use_id"]),
                            str(call["tool_name"]),
                            str(call.get("timing_source") or "message"),
                            call.get("started_at"),
                            call.get("duration_ms"),
                            int(call.get("sample_count") or 0),
                            int(call.get("overlap_n") or 1),
                            call.get("measured_span_ms"),
                            call.get("cpu_usec_exclusive"),
                            call.get("cpu_usec_shared"),
                            call.get("mem_peak_exclusive_bytes"),
                            call.get("mem_peak_shared_bytes"),
                            int(call.get("process_count") or 0),
                            call.get("process_cpu_usec"),
                            call.get("process_mem_peak_bytes"),
                            call.get("process_io_read_bytes"),
                            call.get("process_io_write_bytes"),
                            bool(call.get("process_resources_partial")),
                        )
                        for call in tool_calls
                    ],
                )
            await conn.execute(
                "DELETE FROM agent_process_observations WHERE attempt_id = $1",
                attempt_id,
            )
            if processes:
                await conn.executemany(
                    """
                    INSERT INTO agent_process_observations (
                        attempt_id, process_seq, uid, pid, tgid, ppid, comm, executable,
                        started_at, started_offset_ms, duration_ms, exit_code,
                        observed_fork, observed_exec, observed_exit, tool_call_seqs,
                        cpu_usec, mem_peak_bytes, io_read_bytes, io_write_bytes,
                        io_rchar_bytes, io_wchar_bytes
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13,
                            $14, $15, $16, $17, $18, $19, $20, $21, $22)
                    """,
                    [
                        (
                            attempt_id,
                            int(process["process_seq"]),
                            int(process["uid"]),
                            int(process["pid"]),
                            int(process["tgid"]),
                            process.get("ppid"),
                            str(process["comm"]),
                            process.get("executable"),
                            process.get("started_at"),
                            int(process.get("started_offset_ms") or 0),
                            process.get("duration_ms"),
                            process.get("exit_code"),
                            bool(process.get("observed_fork")),
                            bool(process.get("observed_exec")),
                            bool(process.get("observed_exit")),
                            [int(seq) for seq in process.get("tool_call_seqs") or []],
                            process.get("cpu_usec"),
                            process.get("mem_peak_bytes"),
                            process.get("io_read_bytes"),
                            process.get("io_write_bytes"),
                            process.get("io_rchar_bytes"),
                            process.get("io_wchar_bytes"),
                        )
                        for process in processes
                    ],
                )
            await record_resources(conn, attempt_id, rollup)
            return True

    @override
    async def record_attempt_turn_summary(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        measurement_id: str,
        report_seq: int,
        state: str,
        summary: dict[str, Any],
    ) -> TurnSummaryWrite:
        async with self._pool.acquire() as conn, conn.transaction():
            # The lock makes the read-decide-write below atomic between two checkpoints.
            job_id = await lock_live_attempt(conn, attempt_id, lease_generation)
            if job_id is None:
                return "lease_lost"
            inserted = await conn.fetchval(
                """
                INSERT INTO agent_attempt_resources (
                    attempt_id, job_id, sample_count, coverage, sampler_version,
                    turn_summary, turn_summary_seq, turn_summary_received_at
                )
                VALUES ($1, $2, 0, 0, 'shared-member-v1', $3::jsonb, $4, NOW())
                ON CONFLICT (attempt_id) DO NOTHING
                RETURNING attempt_id
                """,
                attempt_id,
                job_id,
                json.dumps(summary),
                report_seq,
            )
            if inserted is not None:
                await record_member_window(conn, attempt_id, summary)
                return "stored"
            stored = await conn.fetchrow(
                """
                SELECT turn_summary, turn_summary_seq
                FROM agent_attempt_resources
                WHERE attempt_id = $1
                """,
                attempt_id,
            )
            decision = self._turn_summary_decision(
                stored_seq=stored["turn_summary_seq"],
                stored=load_json(stored["turn_summary"]) or {},
                measurement_id=measurement_id,
                report_seq=report_seq,
                state=state,
                summary=summary,
            )
            if decision != "accept":
                return decision
            await conn.execute(
                """
                UPDATE agent_attempt_resources
                SET turn_summary = $2::jsonb,
                    turn_summary_seq = $3,
                    turn_summary_received_at = NOW()
                WHERE attempt_id = $1
                """,
                attempt_id,
                json.dumps(summary),
                report_seq,
            )
            await record_member_window(conn, attempt_id, summary)
            return "stored"

    @staticmethod
    def _turn_summary_decision(
        *,
        stored_seq: int | None,
        stored: dict[str, Any],
        measurement_id: str,
        report_seq: int,
        state: str,
        summary: dict[str, Any],
    ) -> TurnSummaryDecision:
        """Whether an incoming snapshot may replace the stored one."""
        if stored_seq is None:
            # The row holds only the sampler's accounting so far.
            return "accept"
        if report_seq < stored_seq:
            return "conflict"
        if report_seq == stored_seq:
            # An identical payload is a retry; a different one claims the same position.
            return "duplicate" if stored == summary else "conflict"
        # These two outrank recency.
        if stored.get("state") == "final" and state == "collecting":
            return "conflict"
        if stored.get("measurement_id") not in (None, measurement_id):
            return "conflict"
        return "accept"

    @override
    async def notify_question_change(
        self, *, job_id: str, attempt_id: int, lease_generation: int
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            if await lock_live_attempt(conn, attempt_id, lease_generation) != job_id:
                return False
            row = await conn.fetchrow(
                """
                SELECT j.user_id, j.current_attempt_id, j.state, j.thread_id, t.deleted_at
                FROM agent_jobs j JOIN agent_threads t ON t.id = j.thread_id
                WHERE j.id = $1
                """,
                job_id,
            )
            # A no-op for a deleted conversation, so it cannot abort the worker's finish.
            if row["deleted_at"] is not None:
                return True
            if row["current_attempt_id"] != attempt_id or row["state"] != "running":
                return False
            change = OwnerChange(row["user_id"], "question", row["thread_id"])
            await conn.execute(
                "SELECT pg_notify('agent_owner_changes', $1)",
                change.payload(),
            )
        return True
