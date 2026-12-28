"""The errors a live driver raises, importable without the drivers."""

from __future__ import annotations


class DriverError(Exception):
    """Raised when a driver cannot honour a request."""

    #: What a CLI on its owner's sign-in listed before it failed to start, sent on with the
    #: failure (``LISTED_MODELS_HEADER``).
    listed_models: tuple[str, ...] = ()


class AgentChoiceRefused(DriverError):
    """The agent does not run the owner's choice of model or reasoning level.

    A run's owner reads the message, which may end with the agent's own reason.
    """


class NativeSessionGone(DriverError):
    """The agent no longer holds the chat's session, so no later start could resume it.

    The message is written for the chat's owner.
    """


_AGENTS = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "kilo": "Kilo",
    "opencode": "OpenCode",
    "pi": "Pi",
}


def session_gone(agent: str) -> NativeSessionGone:
    """The refusal of an agent that has lost the chat's session, or answers from another."""
    return NativeSessionGone(
        f"{_AGENTS.get(agent, agent)} no longer has this chat's session, so this chat cannot go "
        "on. Start a new task."
    )


class ForkPointTooFar(DriverError):
    """The agent's history is too long to find the turn a Fork starts from in time.

    The Fork's owner reads the message.
    """

    def __init__(self) -> None:
        super().__init__(
            "This chat is too long to fork at this message. Fork it at an earlier message instead."
        )


class ForkPointUnknown(DriverError):
    """The agent's history does not hold the chat's turns, so the Fork's turn cannot be found.

    The Fork's owner reads the message.
    """

    def __init__(self) -> None:
        super().__init__(
            "This chat cannot be forked at this message, because the agent's own history does not "
            "match the chat. You can go on with the chat, and fork it at a message sent from now on."
        )


class UnreadableLine(DriverError):
    """A line that may have ended the turn, or awaits an answer, could not be read."""


class StaleActivationWrite(DriverError):
    """A write was queued by an activation that no longer owns the process."""


class QuestionWriteRefused(DriverError):
    """A queued native answer lost its exact question authority before admission."""


def place_in_history(native_turn_no: int, *, prompts: int, numbered: int) -> int:
    """Where turn ``native_turn_no`` is in a history of ``prompts`` prompts.

    ``numbered`` is the chat's highest number. A history with another count lacks a prompt that
    has a number, or holds one that has none. Nothing tells where, so only the turn that ends it
    can be found: any other raises :class:`ForkPointUnknown`.
    """
    if prompts == numbered:
        return native_turn_no
    if native_turn_no == numbered > prompts > 0:
        return prompts
    raise ForkPointUnknown
