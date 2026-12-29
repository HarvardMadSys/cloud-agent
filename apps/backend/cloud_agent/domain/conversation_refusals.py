"""The refusals of the conversation and turn writes, each with its owner-facing answer.

The store decides these under its locks, before the refused write has changed
anything, and raises them out of its transaction. An owner's request answers
one as the refusal it is; the queue's settlement, which nobody is waiting on,
catches those a waiting message can meet.
"""

from __future__ import annotations

from typing import Any

from cloud_agent.domain.errors import Refused


class ConversationNotFound(Refused):
    """A conversation this owner does not have, answered like a missing one."""

    def __init__(self, thread_id: str) -> None:
        super().__init__("not_found", "not_found", f"No such task: {thread_id}")


class JobNotFound(Refused):
    """A turn this owner does not have, answered like a missing one."""

    def __init__(self, job_id: str) -> None:
        super().__init__("not_found", "not_found", f"No such agent job: {job_id}")


class ClientRequestConflict(Refused):
    """An Idempotency-Key reused with a different submission."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "idempotency_conflict",
            "This Idempotency-Key was already used for a different submission.",
        )


class SessionArchived(Refused):
    """The owner has to unarchive the conversation before it takes another turn."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "session_archived",
            "Unarchive this session before continuing the conversation.",
        )


class SandboxContextLost(Refused):
    """A retained chat whose context can no longer be continued."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "sandbox_context_lost",
            "This chat's retained sandbox has an indeterminate or lost "
            "context and cannot safely accept another message.",
        )


class SessionResetRefused(Refused):
    """A message the agent's CLI would run as a command that drops the chat's session."""

    def __init__(self, commands: tuple[str, ...]) -> None:
        *others, last = (f"/{command}" for command in commands)
        super().__init__(
            "invalid",
            "session_reset_refused",
            f"{', '.join(others)} and {last} do not work in a task. To start over, open New task.",
        )


class ConversationChanged(Refused):
    """An idle-only message whose workspace is not as its sender last saw it."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "conversation_changed",
            "A chat sharing this workspace changed or is still busy. Wait for "
            "all chats' messages to finish, then refresh and try again.",
        )


class AttachmentsUnavailable(Refused):
    """An upload the message names was taken or removed before it could be claimed."""

    def __init__(self, message: str = "") -> None:
        super().__init__(
            "invalid",
            "invalid_attachment_selection",
            message or "One or more uploads are no longer available. Attach them again.",
        )


class PendingMessageNotFound(Refused):
    """A waiting message that is not there any more — deleted, or already sent."""

    def __init__(self) -> None:
        super().__init__(
            "not_found",
            "pending_message_not_found",
            "This message is no longer waiting: it was sent or removed.",
        )


class PendingMessageConflict(Refused):
    """A waiting message that is not as its writer read it.

    ``current`` is the message as it is now, so a stale tab can show what won
    instead of retrying over it. The API adds it to the answer.
    """

    def __init__(self, type: str, message: str, current: dict[str, Any]) -> None:
        super().__init__("conflict", type, message)
        self.current = current


class PendingMessageChanged(PendingMessageConflict):
    """Somebody changed the message since the revision its writer read."""

    def __init__(self, current: dict[str, Any]) -> None:
        super().__init__(
            "revision_conflict",
            "This message changed since you read it. The current version is attached.",
            current,
        )


class PendingMessageHandedOver(PendingMessageConflict):
    """The message is on its way into the running turn."""

    def __init__(self, current: dict[str, Any]) -> None:
        super().__init__(
            "not_editable",
            "This message is being handed to the running turn and cannot change now.",
            current,
        )


class PendingMessageHeld(PendingMessageConflict):
    """The message cannot be sent now while its owner still has to save it."""

    def __init__(self, current: dict[str, Any]) -> None:
        super().__init__(
            "not_editable",
            "This message is being edited or was refused; save it first.",
            current,
        )


class SendNowNotRunning(Refused):
    """The live turn is being stopped, so it takes no message."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "not_running",
            "The turn has not started, or is stopping; the message "
            "stays in line and goes when it can.",
        )


class SendNowModelMismatch(Refused):
    """The message chose a model or source other than the live turn's."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "send_now_model_mismatch",
            "This message chose a different model or source than the "
            "running turn; it stays in line and runs as its own turn on that choice.",
        )


class SendNowSkillMismatch(Refused):
    """The message chose skills other than the live turn's, which got its own with its prompt."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "send_now_skill_mismatch",
            "This message chose different skills than the running turn; it stays in line "
            "and runs as its own turn with them.",
        )


class SendNowHasAttachments(Refused):
    """A turn's uploads arrive with its prompt, not in the middle."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "send_now_has_attachments",
            "A message with uploads starts a turn of its own; it cannot join the running one.",
        )


class SelectedSessionsNotFound(Refused):
    """A selection naming a conversation that is not the owner's, or is deleted."""

    def __init__(self) -> None:
        super().__init__(
            "not_found",
            "not_found",
            "One or more selected sessions are no longer available.",
        )


class SelectedSessionForking(Refused):
    """A selected conversation cannot be deleted while a Fork of it is being made."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "fork_in_progress",
            "A selected session is being forked. Wait for the fork to finish.",
        )


class TurnNotSettled(Refused):
    """A host reported success for a turn it never settled, so its context has no place yet."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "turn_not_settled",
            "A succeeded turn must settle its native context before it finishes.",
        )


class TurnAlreadyWaiting(Exception):
    """The conversation has a queued or running turn, so a yielding one is not appended.

    Not a ``Refused``: an idle-only message is refused before this is asked.
    """
