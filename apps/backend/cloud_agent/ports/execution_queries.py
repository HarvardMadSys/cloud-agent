"""Port: reading attempts.

The read half of execution; nothing here writes.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.turn_endings import Tries


class ExecutionQueries(Protocol):
    """Port: reading attempts."""

    async def newest_attempt(self, *, job_id: str) -> dict[str, Any] | None:
        """The job's newest attempt: when it ran and the context it ran in. None before the first."""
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

    async def tries_so_far(self, *, attempt_id: int, lease_generation: int) -> Tries | None:
        """What came before a running attempt that could not start its turn.

        ``None`` when the attempt's lease is over.
        """
        ...
