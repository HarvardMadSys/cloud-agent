"""Port: reading events, attempts, and the inputs usage is derived from.

The read half of execution. The SSE stream, the usage rollups, and the
telemetry views all draw on it; nothing here writes.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobStreamState


class ExecutionQueries(Protocol):
    """Port: reading events, attempts, and the inputs usage is derived from."""

    async def list_thread_events_after(
        self, *, job_id: str, user_id: str, after_id: int = 0, limit: int = 500
    ) -> tuple[list[dict[str, Any]], bool] | None:
        """Page a whole thread's events, payloads intact, and whether more may follow.

        The per-job read beside this one is scoped to the turn being watched.
        Without this thread read, history keeps only durable messages, so
        everything an earlier turn *did* becomes invisible even though every
        row remains stored.

        Payloads are intentionally preserved: the caller needs tool inputs and
        outputs to reconstruct the historical activity. The result is paged so
        a long thread is not pulled into memory in one response, and large
        events end a page before its ``limit``. Each event carries its payload
        undecoded, as :meth:`job_stream_page`'s do.

        :returns: ``None`` when the job does not exist or is not the caller's,
            matching :meth:`get_thread_for_job`.
        """
        ...

    async def list_shown_thread_events_after(
        self, *, job_id: str, user_id: str, after_id: int = 0, limit: int = 500
    ) -> tuple[list[dict[str, Any]], bool, int] | None:
        """Page the same events without the answer pieces that a complete message replaced.

        Left out are streamed pieces of turns that have ended, when the message that holds their
        whole text is in the log. The first piece with text stays, and so does one that another
        event of the attempt follows, so that everything drawn from the log keeps its place and
        its time. The pieces of an answer that never completed all stay, and so do those of one
        whose message is not in the same page.

        :returns: The events, whether more may follow, and the event to read on after, which can
            be one that was left out. ``None`` as :meth:`list_thread_events_after`.
        """
        ...

    async def thread_stats(self, *, job_id: str, user_id: str) -> dict[str, Any] | None:
        """Return the thread id and its incrementally persisted summary.

        Unchanged attempt rollups are reused. Only attempts whose newest event
        sequence differs from the stored reducer version load compact events,
        so a repeat read never transfers the thread's historical event rows.

        :returns: ``None`` when the job does not exist or is not the
            caller's, matching :meth:`get_thread_for_job`.
        """
        ...

    async def job_attempts_telemetry(self, *, job_id: str) -> list[dict[str, Any]]:
        """Read lightweight attempt summaries without tool or process rows."""
        ...

    async def trajectory_timings(
        self, *, job_ids: list[str], user_id: str, max_attempts: int
    ) -> dict[str, Any]:
        """Read a bounded owner-fenced set of compact attempt timing rows, in one statement.

        The metadata row survives an empty attempt set, an authorization
        mismatch and an oversized result. Callers can therefore distinguish
        all three without another ownership/count query. Tool and process
        detail stays on :meth:`job_turn_telemetry`; only exactness of the tool
        timing aggregate is reduced here.
        """
        ...

    async def get_attempt(self, *, job_id: str, attempt_id: int) -> dict[str, Any] | None:
        """Return one attempt of one job, by its exact id.

        Bounded to the job on purpose: an attempt id is unique on its own, but
        a caller that authenticated as this job has no business reading any
        other job's attempt, and putting the constraint in the query means the
        check cannot be forgotten by a caller.

        The generation is included because a credential names one, and a
        record that names it must be reporting on the attempt it belongs to.

        ``thread_sandbox`` is decoded here rather than left as the JSONB text
        asyncpg hands back for a ``to_jsonb`` projection. Callers read it as a
        mapping -- the ingest needs the sandbox and host that served *this*
        attempt -- and text fails at ``.get()`` with an ``AttributeError`` that
        only a real database produces.
        """
        ...

    async def job_turn_telemetry(
        self, *, job_id: str, attempt_id: int | None = None
    ) -> dict[str, Any] | None:
        """Read one job-scoped attempt, defaulting to the newest attempt.

        Newest attempt rather than the current one: a retried turn's earlier
        attempts each have their own window, and the one a reader wants is the
        one that produced the result in front of them. One repeatable-read
        snapshot keeps the aggregate, per-call rows, and process rows from
        different rollup retries out of the same response. The child rows stay
        separate statements so counters arrive as numbers rather than as JSON
        this pool would hand back as text.
        """
        ...

    async def list_events_after(
        self, *, job_id: str, after_id: int = 0, limit: int = 500
    ) -> tuple[list[dict[str, Any]], bool]:
        """Page a job's events as :meth:`list_thread_events_after` pages its thread's.

        The events are those with a global id strictly greater than the cursor.
        """
        ...

    async def job_stream_page(
        self, *, job_id: str, user_id: str, after_id: int, limit: int
    ) -> tuple[list[dict[str, Any]], JobStreamState, bool] | None:
        """One wake-up of a job's event stream: its next events, its state, whether more may follow.

        The page ends at ``limit`` events or with the event that makes it large.

        Each event carries its payload undecoded, as ``payload_json``: the
        stored ``jsonb`` text (``None`` for no payload), which the stream writes
        into its frame as it is. The state is the owned job's, from the same
        snapshot as the page's last events. ``None`` when the job is not this
        owner's.
        """
        ...
