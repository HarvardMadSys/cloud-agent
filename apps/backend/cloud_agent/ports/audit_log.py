"""Port: the admin audit trail, read back for the Audit log page.

A port of its own rather than a second method on
:class:`cloud_agent.ports.audit.AuditRepository`: a handler that records an
action is not handed — or faked with — the ability to read every other one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime


class AuditLogQueries(Protocol):
    """Port: the admin audit trail, read back newest first."""

    async def list_admin_actions(
        self,
        *,
        actions: Sequence[str] = (),
        actor_types: Sequence[str] = (),
        subject_user_id: str | None = None,
        target: tuple[str, str] | None = None,
        action: str | None = None,
        actor: str | None = None,
        target_text: str | None = None,
        text: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        before_id: int | None = None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Return up to ``limit`` audit rows, newest first.

        Newest first by ``id``, which only grows, so ``before_id`` pages
        through rows written while the page was open without repeating or
        skipping one. Every filter is a condition on the row itself, so the
        same filters with the next ``before_id`` continue the same list.

        The text filters match case-insensitively anywhere in the columns they
        name, joined by spaces, with ``%`` and ``_`` taken literally.

        Args:
            actions: Keep only these exact actions. Empty keeps every action.
            actor_types: Keep only rows whose actor is of these kinds. Empty
                keeps every actor.
            subject_user_id: Keep only rows about this user: the account
                itself, or something it owns.
            target: Keep only rows that acted on this ``(type, id)``.
            action: Keep only this exact action.
            actor: Keep only rows whose actor id or recorded name contains this.
            target_text: Keep only rows whose target type, id or name, or the
                affected user's id or name, contains this.
            text: Keep only rows that contain this in any of the above, the
                action, the caller's address, the reason or the details.
            since: Keep only rows recorded at or after this instant.
            until: Keep only rows recorded before this instant.
            before_id: Keep only rows older than this one, for the next page.
            limit: The most rows to return.

        Returns:
            Rows with ``id``, ``action``, ``actor_id``, ``actor_type``,
            ``actor_label``, ``admin_ip``, ``target_user_id``,
            ``subject_label``, ``target_type``, ``target_id``,
            ``target_label``, ``details`` (decoded, or ``None``), ``success``,
            ``outcome``, ``reason``, ``correlation_id``, ``created_at``, the
            final result of a ``requested`` row as ``result`` and
            ``result_at`` (``None`` while it is still running), and
            ``progress_at``: when a server operation still running last
            changed (``None`` for any other row). A server request whose
            operation is gone and left no result has the ``result``
            ``unrecorded``, with no ``result_at``.
        """
        ...

    async def first_actions(
        self, *, action: str, target_type: str, target_ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        """Return the oldest row of ``action`` on each of these targets.

        Answers "who added this" for a record that does not keep it itself:
        the compute pages name who added each account and SSH key from its
        ``agent.compute.connection.create`` row.

        Args:
            action: The exact action, such as ``agent.compute.connection.create``.
            target_type: What the action acts on, such as ``compute_connection``.
            target_ids: The targets to look up. Empty reads nothing.

        Returns:
            One row per target that has one, by target id, with the columns
            :meth:`list_admin_actions` returns. A target without a row (its
            write failed) is absent.
        """
        ...

    async def write_failures_since(self, since: datetime) -> tuple[int, datetime | None]:
        """How many audit writes failed since ``since``, and when the latest did."""
        ...
