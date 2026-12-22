"""Port: creating and mutating conversations and their jobs.

The write half of the conversation surface: submission, follow-ups,
archiving, titles, and the replay check that makes a resend safe.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.schemas.goals import GoalInput


class ConversationCommands(Protocol):
    """Port: creating and mutating conversations and their jobs."""

    async def merge_read_receipts(
        self, *, user_id: str, receipts: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Advance owned completion receipts, ignoring invalid or obsolete inputs, without modifying chat activity."""
        ...

    async def create_job(
        self,
        *,
        user_id: str,
        repo: str | None,
        task_prompt: str,
        runtime: str,
        model: str,
        model_connection_id: str | None = None,
        execution_profile: str | None = None,
        reasoning_effort: str | None = None,
        base_sha: str | None = None,
        environment_selection: dict[str, Any],
        plugins: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
        mcp_bindings: list[dict[str, Any]] | None = None,
        skills: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        goal: GoalInput | None = None,
        client_request_id: str | None = None,
        client_request_fingerprint: str | None = None,
        ssh_server_ids: list[str] | None = None,
        max_queued_turns_per_user: int = 0,
        personal_host: str | None = None,
    ) -> JobRow:
        """Create a queued job and return it.

        ``personal_host`` runs the conversation on that machine of its owner's
        (``agent_runner_hosts.owner_user_id``) and on no other, for good:
        ``None`` runs it on the managed pool. A machine that is not the
        owner's, or whose access was revoked, raises
        ``PersonalMachineUnavailable`` and nothing is created.

        A null ``repo`` creates a temporary workspace: a conversation whose
        sandbox starts empty and whose turns are never published.

        ``environment_selection`` chooses the environment the conversation is
        bound to (:func:`bind_environment`), and its setup script; the binding
        is frozen in this transaction, so every conversation created has one.

        ``ssh_server_ids`` are enabled for the new chat in this transaction,
        so its first claim already carries them; any that is not the owner's
        ready server raises ``SshServerUnavailable`` and nothing is created.

        ``goal`` sets the conversation's completion condition in the same
        transaction that creates it, so the first turn is already working
        toward it rather than learning about it one turn later.

        Callers that do not name a profile still go through the deployment's
        server-owned default.  This matters for internal producers that call
        the store directly: bypassing the HTTP route must not silently turn a
        secure deployment's jobs into ``trusted-v1`` work.

        ``client_request_id`` is the caller's key for this one submission,
        unique per owner, with ``client_request_fingerprint`` describing what
        was submitted under it. A resend with the same pair returns the job
        the first send created; the same key with a different fingerprint
        raises ``ClientRequestConflict`` instead of returning someone
        else's task. Both or neither.

        ``max_queued_turns_per_user`` is how many turns the owner may have
        queued, 0 for no limit. At the limit this raises
        ``QueuedTurnLimitReached`` and creates nothing.
        """
        ...

    async def create_goal_round(
        self,
        *,
        conn: Any,
        thread_id: str,
        goal_id: str,
        revision: int,
        round_number: int,
        prompt: str,
        client_request_id: str,
        client_request_fingerprint: str,
        wakeup_id: str | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> JobRow | None:
        """Append one automatic round inside the caller's transaction.

        The scheduling obligation and the turn it produced commit together —
        that pair is the whole reason this appends on the caller's transaction
        rather than one of its own. ``conn`` is already holding the
        conversation's lock, taken by the controller before it read the state
        this decision was made from, so nothing can be appended between the read
        and this write.

        Returns ``None`` when this event already produced a round. That is not
        an error: a replayed wakeup is supposed to find the work it already did
        rather than starting a second turn, and the identity that makes it find
        it is the turn that triggered the decision. It also returns ``None``
        when the conversation is gone.

        Raises ``QueuedTurnLimitReached``, having written nothing, when the
        owner already has ``max_queued_turns_per_user`` queued turns (0: no
        limit). The caller's transaction stays usable: the controller puts the
        wakeup back in it.
        """
        ...

    async def set_sessions_archived(
        self, *, thread_ids: list[str], user_id: str, archived: bool
    ) -> dict[str, Any]:
        """Set every owned selected thread's archive state, or change none.

        A selected conversation's side chats are archived or restored with it.
        The sessions returned are the selection's, as the owner chose them.

        Raises ``SelectedSessionsNotFound`` when one of them is not the owner's.
        """
        ...

    async def delete_sessions(self, *, thread_ids: list[str], user_id: str) -> dict[str, Any]:
        """Irreversibly hide chats from their owner while retaining audit rows.

        A chat need not be archived or idle. The thread lock serializes owner
        deletion against follow-up insertion, native-fork preparation and
        archive changes, so the same commit can end everything the chat would
        otherwise keep doing: queued turns are cancelled, a running turn is
        asked to stop, an active goal is paused, and the chat's residency is
        released. The caller asks each returned residency's host to close
        that member's process; a missed request is repeated by the host's next
        residency heartbeat, which now finds it lost.

        The job, residency and sandbox ledgers are kept. A fork's shared
        workspace is never removed here; the sandbox deletion worker removes a
        stopped sandbox once every chat in it is deleted.

        Files the owner uploaded are the exception: those rows are deleted
        rather than hidden, because they are the owner's content rather than an
        audit trail, and nothing else would ever remove them.

        A selected conversation's side chats are deleted with it, since no list
        shows them; their residencies are among those released. The
        ``thread_ids`` returned are the selection, as the owner chose it.

        Raises ``SelectedSessionsNotFound``, or ``SelectedSessionForking`` while
        a Fork of a selected chat is being made. Nothing is deleted then.
        """
        ...

    async def set_thread_archived(
        self, *, job_id: str, user_id: str, archived: bool
    ) -> dict[str, Any] | None:
        """Archive or restore the owned thread containing ``job_id``.

        Its side chats are archived or restored with it.
        """
        ...

    async def set_thread_title(
        self, *, job_id: str, user_id: str, title: str
    ) -> dict[str, Any] | None:
        """Rename the owned conversation without changing any turn's prompt."""
        ...

    async def adopt_agent_title(
        self, *, job_id: str, attempt_id: int, lease_generation: int, title: str
    ) -> bool:
        """Name the conversation after its agent's own name for it; whether it was.

        From the attempt holding the live lease of any of the conversation's
        turns, and only while the title is the one taken from the prompt
        (``fallback``) or an earlier agent name (``generated``), never over an
        owner's rename or a fork's inherited title. The title is stored as
        ``generated``. A first turn's prompt starts with the platform's notes,
        so Claude Code runs a ``/rename`` only from a later turn. A rename that
        commits first is seen here, as the row is re-read once its lock is free.
        """
        ...

    async def set_thread_pinned(
        self, *, job_id: str, user_id: str, pinned: bool
    ) -> dict[str, Any] | None:
        """Pin or unpin the owned thread containing ``job_id``."""
        ...

    async def replayed_submission(
        self, *, user_id: str, client_request_id: str, fingerprint: str | None
    ) -> JobRow | None:
        """The job an owner's key already made, or ``None`` for a new key.

        Raises ``ClientRequestConflict`` when the key named another submission.

        Public because the routes ask it *before* their checks that can change
        between two sends of one submission — model resolution, repo
        entitlement, tool-server connections, whether the session is still
        open. A resend must reach the job the first send made whatever has
        happened since; only a key that has never been used runs those checks.
        :meth:`create_job` still asks it itself, and the message queue asks
        its own under the conversation's lock, so a race that slips past the
        route is still resolved by the unique index rather than by a second
        task.
        """
        ...
