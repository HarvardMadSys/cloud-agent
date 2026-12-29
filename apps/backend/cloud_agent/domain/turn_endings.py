"""What becomes of a running turn when its attempt ends, as functions over facts.

There is one function per way an attempt ends: :func:`finished`, :func:`handed_back` and
:func:`lease_expired`. The turn ledger (``storage/_sql/turn_ledger.py``) reads the facts under its
locks and writes what they decide. A fact that it learns only while it writes, such as that the
chat was lost, makes it ask again.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

from cloud_agent.domain.execution import CANCELLED, FAILED, QUEUED, SUCCEEDED, TERMINAL_STATES
from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED

#: What the reason of a turn that the platform stopped goes on with when its chat was lost too.
CHAT_LOST = "The agent did not end its turn properly, so this chat cannot go on. Start a new task."

# Why no queued turn of a chat can run any more, each the end of a sentence.
CONTEXT_LOST = "an earlier turn lost the retained sandbox context"
CHECKPOINT_LOST = "the sandbox could not be restored"


def not_run_because(cause: str) -> str:
    """The detail of a queued turn that fails."""
    return f"not run because {cause}"


@dataclass(frozen=True, slots=True)
class SettledOutcome:
    """How the host has decided that a turn ends, stored as the turn settles.

    Its finish says the same, once the turn's last events are stored.
    """

    #: One of ``TERMINAL_STATES``.
    state: str
    detail: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class RunningTurn:
    """What a turn's own row says as its attempt ends."""

    #: A Stop waits for it, its owner's or the platform's.
    cancel_requested: bool = False
    #: Why the platform stopped it or its run was cut short, for its owner to read.
    stop_reason: str | None = None
    detail: str | None = None
    #: ``None`` if the turn has not settled, or if its host did not say or was not understood.
    outcome: SettledOutcome | None = None


class Reached(Enum):
    """How far a turn got whose attempt ended without a word, by what its chat's membership names."""

    #: At most a restore had begun: the prompt was not sent.
    NOTHING = "nothing"
    #: The agent may have run, or a container may exist, with nobody to say so.
    RESERVED = "reserved"
    #: Its prompt was admitted, and nobody knows what came of it.
    ADMITTED = "admitted"
    #: The agent ended the turn. Only the job's end is missing.
    SETTLED = "settled"

    @property
    def loses_chat(self) -> bool:
        """Whether nobody can say what the agent's history holds."""
        return self in (Reached.RESERVED, Reached.ADMITTED)


class Goal(Enum):
    """What the turn's end asks of the goal, if the turn was an automatic round of it."""

    #: Nothing: the turn runs again.
    WAITS = "waits"
    #: To judge the round, and ask for the next one or end.
    JUDGES = "judges"
    #: To pause: nobody reported on the round, so nothing would ask for the next one.
    PAUSES = "pauses"


@dataclass(frozen=True, slots=True)
class Ending:
    """What becomes of a turn, and of what waits for it."""

    #: ``QUEUED`` when it runs again, and with it the messages that were sent into it. Else one of
    #: ``TERMINAL_STATES``.
    state: str
    detail: str | None
    goal: Goal
    #: What a goal that pauses says, if it is not the usual text.
    goal_detail: str | None = None
    #: The terminal replay resumes the turn's terminals, since its host did not.
    terminals_left: bool = False
    #: Why no turn queued in the chat can run any more. ``None`` if they may: only those whose
    #: chat was lost otherwise fail.
    chat_ends: str | None = None
    #: The turn's last events may be missing. Its report on a goal counts as one that could not be
    #: read, and a message sent into it that is still on its way stops the queue: the agent may
    #: have it.
    events_missing: bool = False


def finished(
    turn: RunningTurn, state: str, said: str | None, *, terminals_left: bool, chat_lost: bool
) -> Ending:
    """The host, or the control plane as it claims the turn, reports the end ``state``.

    ``said`` is the detail it gives. The chat is lost when the turn never settled and its prompt was
    admitted, or no container is left.
    """
    if state not in TERMINAL_STATES:
        raise ValueError(f"a turn does not end {state}")
    return Ending(
        state,
        _ended_detail(turn, state, said, chat_lost=chat_lost),
        Goal.JUDGES,
        terminals_left=terminals_left,
        chat_ends=CONTEXT_LOST if chat_lost else None,
    )


def handed_back(turn: RunningTurn, *, checkpoint_lost: bool) -> Ending:
    """The claim is given back before the prompt was admitted.

    ``checkpoint_lost`` when its host found the chat's checkpoint invalid and it is given up.
    """
    chat_ends = CHECKPOINT_LOST if checkpoint_lost else None
    if turn.cancel_requested:
        # Nothing would ever move a queued turn that a Stop waits for.
        return Ending(
            CANCELLED,
            _ended_detail(turn, CANCELLED, None),
            Goal.PAUSES,
            "the automatic round was cancelled before it ran",
            terminals_left=True,
            chat_ends=chat_ends,
        )
    if checkpoint_lost:
        return Ending(
            FAILED,
            not_run_because(CHECKPOINT_LOST),
            Goal.PAUSES,
            "the automatic round could not run: its sandbox could not be restored",
            chat_ends=chat_ends,
        )
    return Ending(QUEUED, turn.detail, Goal.WAITS)


def how_far(
    *,
    job_id: str,
    attempt_id: int,
    admitted_job_id: str | None,
    last_settled_job_id: str | None,
    active_attempt_id: int | None,
) -> Reached:
    """How far the turn ``job_id`` got, by what its chat's membership names."""
    # Whatever else it names: a settled prompt that ran again would run twice.
    if last_settled_job_id == job_id:
        return Reached.SETTLED
    if admitted_job_id == job_id:
        return Reached.ADMITTED
    if active_attempt_id == attempt_id:
        return Reached.RESERVED
    return Reached.NOTHING


def lease_expired(
    turn: RunningTurn, reached: Reached, *, attempts: int, max_attempts: int
) -> Ending:
    """The attempt's lease ended without a finish.

    A settled turn ends as its host decided, if the host said so when it settled. ``attempts``
    counts those that ran, this one included. One that was handed back is free.
    """
    if turn.outcome is not None and reached is Reached.SETTLED and not turn.cancel_requested:
        decided = finished(
            turn, turn.outcome.state, turn.outcome.detail, terminals_left=True, chat_lost=False
        )
        return replace(decided, events_missing=True)
    said = _said_of_expired(turn, reached)
    if turn.cancel_requested:
        state = CANCELLED
    elif reached is not Reached.NOTHING:
        state = FAILED
    elif attempts >= max_attempts:
        state, said = FAILED, f"exhausted {max_attempts} attempts (lease expired)"
    else:
        return Ending(QUEUED, turn.detail, Goal.WAITS)
    lost = reached.loses_chat
    return Ending(
        state,
        _ended_detail(turn, state, said, chat_lost=lost),
        Goal.PAUSES,
        terminals_left=True,
        chat_ends=CONTEXT_LOST if lost else None,
    )


def _said_of_expired(turn: RunningTurn, reached: Reached) -> str | None:
    if reached is Reached.NOTHING:
        return None
    if reached is Reached.SETTLED:
        if turn.cancel_requested:
            return "cancelled after the Agent CLI turn settled"
        return (
            "Agent CLI context settled, but job finalization expired; the prompt was not replayed"
        )
    if turn.cancel_requested:
        return "cancelled after an indeterminate retained Agent CLI turn"
    if reached is Reached.ADMITTED:
        return "retained Agent CLI turn became indeterminate after prompt admission"
    return "retained sandbox activation lease expired; context marked lost"


def _ended_detail(
    turn: RunningTurn, state: str, said: str | None, *, chat_lost: bool = False
) -> str | None:
    """What the owner reads.

    The reason why the turn was stopped comes before what its host says, which knows only that it
    was stopped and names the owner. A turn that was cut short has its reason, whoever ends it.
    """
    reason = turn.stop_reason
    if reason is not None:
        if chat_lost and state != SUCCEEDED:
            return f"{reason} {CHAT_LOST}"
        if state == CANCELLED or RUN_INTERRUPTED in reason:
            return reason
    return turn.detail if said is None else said
