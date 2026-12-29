"""The errors a live driver raises, importable without the drivers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_shared.runtime_catalog import runtime_definition

if TYPE_CHECKING:
    from cloud_agent_shared.interrupted_runs import NumberedTurns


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


#: What :func:`session_gone` calls an agent, where that is not its display name in the catalog.
_AGENTS = {
    "kilo": "Kilo",
    "pi": "Pi",
    "grok": "grok",
    "muse": "muse",
    "antigravity": "antigravity",
}


def session_gone(agent: str) -> NativeSessionGone:
    """The refusal of an agent that has lost the chat's session, or answers from another.

    ``agent`` is a runtime id, or already the agent's name.
    """
    definition = runtime_definition(agent)
    name = _AGENTS.get(agent) or (definition.display_name if definition else agent)
    return NativeSessionGone(
        f"{name} no longer has this chat's session, so this chat cannot go on. Start a new task."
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
            "match the chat. You can go on with the chat. A Fork at another message may still work."
        )


class UnreadableLine(DriverError):
    """A line that may have ended the turn, or awaits an answer, could not be read."""


class StaleActivationWrite(DriverError):
    """A write was queued by an activation that no longer owns the process."""


class QuestionWriteRefused(DriverError):
    """A queued native answer lost its exact question authority before admission."""


def place_in_history(native_turn_no: int, *, prompts: int, numbered: NumberedTurns) -> int:
    """Where turn ``native_turn_no`` is in a history of ``prompts`` prompts.

    A history that holds fewer prompts than the chat has numbers lacks some of its interrupted
    turns'. The turn is found if it is certain how many of those come before its end: all, none,
    or as many as leave no other choice. The turn that ends the chat always ends the history.
    Anything else raises :class:`ForkPointUnknown`. ``claude-session-fork`` and
    ``http-agent-live-bridge`` have the same rule for the histories that they read.
    """
    missing = numbered.latest - prompts
    if missing == 0:
        return native_turn_no
    if native_turn_no == numbered.latest > prompts > 0:
        return prompts
    before = min(missing, numbered.interrupted_to)
    if (
        missing < 0
        or missing > numbered.interrupted_to + numbered.interrupted_after
        or before > max(0, missing - numbered.interrupted_after)
        or before >= native_turn_no
    ):
        raise ForkPointUnknown
    return native_turn_no - before
