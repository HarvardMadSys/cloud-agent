"""Port: incidents a host reports for its sandboxes, and what each chat was told.

Declared here, beside the code that calls it, so the heartbeat and the claim
depend on the operations they need rather than on the whole sandbox
repository. Incidents are rows of the sandbox's append-only event table
(``agent_sandbox_events``, ``incident.<kind>``); see "Sandbox incidents" in
``docs/developer/operations.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


class SandboxIncidentRepository(Protocol):
    """Port: store incidents with their notices, and track what a chat was told."""

    async def record_sandbox_incidents(
        self,
        *,
        host: str,
        sandbox_id: str,
        generation: int,
        incidents: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Store a host's rows for a sandbox that host holds; the rows newly stored.

        Each row is ``{event_type, details, notice?}``. A row whose
        ``incident_id`` is already stored is not stored again and is not
        returned. A sandbox the host does not hold stores nothing.

        A ``notice`` (``{payload, thread_id}``) is a ``lifecycle`` payload for
        the running turns the row concerns: every member's, or only
        ``thread_id``'s. It is appended, lease-fenced, in the transaction that
        stores the row, so either both happen or neither does, and a row
        stored once is never notified twice. Once that commits, those turns'
        streams are woken to read it.
        """
        ...

    async def untold_incidents(
        self, *, thread_id: str, kinds: Sequence[str], limit: int
    ) -> dict[str, Any] | None:
        """The incidents ``thread_id`` has not been told, of ``kinds``.

        ``{"through_id", "rows", "total"}``: ``through_id`` is the newest
        incident of the chat's sandbox, of any kind, which the cursor may move
        to; ``rows`` the newest ``limit`` of those to tell, each
        ``{id, event_type, details}``. A chat never told anything is told
        nothing and starts at ``through_id``. ``None`` when its sandbox has no
        incident. An archive or checkpoint that was not stored is left out once
        the sandbox has a later checkpoint.
        """
        ...

    async def show_in_attempt(
        self, *, attempt_id: int, lease_generation: int, job_id: str, payload: Mapping[str, Any]
    ) -> None:
        """Append a notice to one running turn and wake its streams; nothing without its lease."""
        ...

    async def mark_attempt_incidents(
        self, *, attempt_id: int, thread_id: str, through_id: int
    ) -> None:
        """Record what an attempt's prompt told; its ``turn_started`` moves the cursor there."""
        ...
