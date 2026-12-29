"""Port: the messages an owner has written but the platform has not sent yet.

A thread's queue of pending messages, and the one transaction that turns the
first of them into the next turn. Every write is scoped to the owner, and every
change to a message is conditional on the revision the caller read, so two tabs
produce one winner and a loser that can see what won.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.pending_messages import PreparedHead, SettleOutcome


class PendingMessageRepository(Protocol):
    """Port: a thread's pending messages, and settling its queue."""

    async def submit_message(
        self,
        *,
        thread_id: str,
        user_id: str,
        prompt: str,
        skill_ids: list[int] | None,
        attachment_ids: list[int] | None,
        model: str | None,
        reasoning_effort: str | None,
        client_request_id: str | None = None,
        client_request_fingerprint: str | None = None,
        require_idle: bool = False,
        expected_latest_job_id: str | None = None,
        reset_reasoning_effort: bool = False,
        skills: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        model_connection_id: str | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> dict[str, Any]:
        """Put one message at the end of the owner's thread's queue.

        Answers ``{"message": row}``; ``{"job_id": id}`` for an idle-only turn
        or when this key already made a turn. Raises, having written nothing,
        ``ConversationNotFound``, ``SessionArchived``, ``ClientRequestConflict``,
        ``AttachmentsUnavailable``, or for an idle-only action
        ``ConversationChanged`` or ``SandboxContextLost``.

        An idle-only action locks its membership, then its sandbox group after
        the thread lock. It requires the expected newest turn, no live turn,
        waiting message, active member or Fork in the shared group. Using the
        resolved skills, attachments and effort choices, it creates the turn
        in this same transaction, never a pending message. It replays its original receipt before these checks,
        but cannot newly queue behind or resume waiting work.

        When nothing in the thread is running this is also the owner deciding
        to continue: a pause is cleared and the newest turn's ending counts as
        seen, so older waiting messages go first and this one follows them. A
        turn its owner has stopped counts as not running, so its ending does
        not pause what they sent since.
        Normal submissions also lock their membership then group before writing
        the queue, if present, so they cannot race an idle-only group's check.

        Raises ``QueuedTurnLimitReached``, having written nothing, when the
        message would become a turn now and the owner already has
        ``max_queued_turns_per_user`` queued turns (0: no limit). A message
        behind a live turn or another message is accepted and waits.
        """
        ...

    async def replayed_message(
        self, *, user_id: str, client_request_id: str, fingerprint: str | None
    ) -> dict[str, Any] | None:
        """The message an owner's key already made, or ``None``.

        ``{"message": row}`` while it waits, ``{"job_id": id}`` once the running turn it was sent
        into has it. One that became a turn of its own is ``replayed_submission``'s. Raises
        ``ClientRequestConflict`` when the key named another submission, or a message its owner
        has deleted.
        """
        ...

    async def key_holder(self, *, user_id: str, client_request_id: str) -> dict[str, Any] | None:
        """What an owner's key made, whatever the request asked for.

        ``{"message": row}`` while the message waits, ``{"job_id": id}`` once it is a turn, and
        with ``inputs`` too, the messages sent into that turn, once it was sent into one.
        """
        ...

    async def queue_state(self, *, thread_id: str, user_id: str) -> dict[str, Any] | None:
        """The owner's thread's pause reason and messages, or ``None`` if not theirs."""
        ...

    async def edit_message(
        self,
        *,
        thread_id: str,
        user_id: str,
        message_id: str,
        revision: int,
        changes: dict[str, Any],
    ) -> dict[str, Any]:
        """Change what a message says or whether it is held, at the revision read.

        ``changes`` holds only what the caller set: ``prompt``, ``skill_ids``,
        ``attachment_ids``, ``model``, ``reasoning_effort`` and ``state``
        (``held`` or ``queued``). Answers ``{"message": row}``. Raises, having
        changed nothing, ``PendingMessageNotFound``, ``PendingMessageChanged``,
        ``PendingMessageHandedOver`` or ``AttachmentsUnavailable``.
        """
        ...

    async def delete_message(
        self, *, thread_id: str, user_id: str, message_id: str, revision: int
    ) -> dict[str, Any]:
        """Remove a message at the revision read; its uploads return to staged.

        The uploads are released by the foreign key, in this statement: they go
        back to being ordinary staged uploads, as if never attached. Raises what
        :meth:`edit_message` does, except for uploads.
        """
        ...

    async def resume_queue(self, *, thread_id: str, user_id: str) -> dict[str, Any]:
        """Clear the owner's pause so the queue may move again.

        The ending of a turn that runs on may pause it again; that of a turn its
        owner has already stopped does not.

        Answers ``{"queue_paused_reason": None}``. Raises
        ``ConversationNotFound`` or ``SessionArchived``.
        """
        ...

    async def begin_send_now(
        self, *, thread_id: str, user_id: str, message_id: str, revision: int
    ) -> dict[str, Any]:
        """Choose one waiting message to go into the live turn.

        Under the thread's lock the message must be ``queued`` at the revision
        the owner read and carry no uploads — a turn's uploads arrive with its
        prompt, not in the middle. Then, by what the conversation is doing:

        - nothing is live: this is an ordinary send, so a paused queue
          continues and ``{"idle": True}`` asks the caller to settle it;
        - its newest turn is being stopped: ``SendNowNotRunning`` is raised;
        - a turn is live, running or still waiting for a host: the message
          becomes ``sending``, tied to that turn, and ``{"message", "job_id",
          "attempt_id"}`` names what to hand it to. ``attempt_id`` is ``None``
          until a host has the turn.

        The other refusals, raised with nothing changed, are an edit's, plus
        ``PendingMessageHeld``, ``SendNowHasAttachments``, ``SessionArchived``,
        ``SendNowSkillMismatch`` when it chose other skills than the turn's,
        and ``SendNowModelMismatch`` when the message chose a model or source
        other than the live turn's (it stays queued for its own turn).
        """
        ...

    async def claim_send_now_handoff(
        self, *, message_id: str, revision: int, lease_seconds: float
    ) -> dict[str, Any] | None:
        """Lease one running turn's handoff at the revision the caller saw.

        The lease is durable and reclaimable after ``lease_seconds``. Only one
        control-plane process can win a revision; the result names the message,
        target job, and exact current attempt it owns. ``None`` also while a message
        sent into the same turn earlier still waits to be delivered.
        """
        ...

    async def recoverable_send_now_handoffs(
        self, *, lease_seconds: float, limit: int = 50, job_id: str | None = None
    ) -> list[dict[str, Any]]:
        """List unclaimed or expired handoffs whose target attempt is running.

        Of each turn, or of ``job_id`` alone, only the message to deliver next, if any may be.
        A process may claim them without holding a lock over sandbox manager I/O.
        """
        ...

    async def mark_send_now_handoff_accepted(
        self, *, message_id: str, revision: int, attempt_id: int
    ) -> bool:
        """Record acceptance only for the exact current live, unexpired attempt."""
        ...

    async def expired_send_now_handoffs(
        self,
        *,
        wait_seconds: float,
        longest_wait_seconds: float,
        lease_seconds: float,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List reclaimable handoffs whose turn ended or has no host to take them.

        A turn waits for a host ``wait_seconds`` from the message or, if later, from the end of
        its last attempt. One that hosts keep giving back holds a message no longer than
        ``longest_wait_seconds``. A turn that still runs may have taken the message, even once
        its lease has expired or a Stop waits for it: that message is left to the turn's end.
        """
        ...

    async def return_to_queue(
        self,
        *,
        message_id: str,
        revision: int,
        last_error: str | None = None,
        attempt_id: int | None = None,
    ) -> dict[str, Any] | None:
        """Put a message its turn will not take back in line, as it was.

        ``revision`` is the one it took when it was chosen to send now; a
        message the queue has moved on from since — taken by the turn, or
        already back in line — is left alone. ``last_error`` persists a
        recovery status for a request whose original HTTP response is gone.
        ``attempt_id`` additionally fences a live sandbox manager answer to the exact
        live, unexpired attempt it addressed. If that attempt expires during
        sandbox manager I/O, the turn's end decides what becomes of the message. Returns the
        message as it now is, or ``None`` when it is gone.
        """
        ...

    async def settle_queue(
        self,
        *,
        thread_id: str,
        prepared: PreparedHead | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> SettleOutcome:
        """Act on the newest turn's ending, and send the first message if it may go.

        One transaction under the thread's lock. A turn that is still running
        means nothing to do. A newest turn that ended ``failed`` or
        ``cancelled`` and has not been acted on pauses a non-empty queue. A
        paused, archived, empty or held-at-the-front queue sends nothing.
        Otherwise the first message becomes the next turn — but only with a
        ``prepared`` check made for exactly that message and that turn; without
        one the outcome names the message and the turn to check.

        While the owner has ``max_queued_turns_per_user`` queued turns (0: no
        limit) the first message stays ``queued``, exactly as it was, and the
        outcome says ``over_limit``. The periodic sweep tries it again.
        """
        ...

    async def threads_to_settle(
        self, *, limit: int = 50, after: str | None = None, max_queued_turns_per_user: int = 0
    ) -> list[str]:
        """Threads whose queue a settlement could move or pause right now.

        For the periodic sweep: a turn that ended without the finish route —
        the reaper's verdict, a control plane restarted mid-request — still
        gets its queue acted on. In thread order, from past ``after`` when
        given, so a sweep can page through them all.

        A thread that has only a message to send is left out while its owner
        has ``max_queued_turns_per_user`` queued turns (0: no limit): the
        settlement would leave it as it is.
        """
        ...
