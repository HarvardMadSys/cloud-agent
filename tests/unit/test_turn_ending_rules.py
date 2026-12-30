"""What becomes of a turn that ends: every case of the rules, without a database."""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import pytest

from cloud_agent.domain.execution import (
    CANCELLED,
    FAILED,
    QUEUED,
    RUNNING,
    SUCCEEDED,
    TERMINAL_STATES,
)
from cloud_agent.domain.reservation_refusals import ReservationDeferred
from cloud_agent.domain.turn_endings import (
    CHAT_LOST,
    CHECKPOINT_LOST,
    CONTEXT_LOST,
    SANDBOX_LOST,
    Ending,
    Goal,
    Reached,
    RunningTurn,
    SettledOutcome,
    Tries,
    called_off,
    context_found_lost,
    context_lost,
    fails_instead,
    finished,
    handed_back,
    how_far,
    lease_expired,
    left_to_its_lease,
    stopped_in_queue,
    wait_before_retry,
)
from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED

_ACCESS = "Agent access ended."
_CUT_SHORT = f"{RUN_INTERRUPTED} Try again."

_RUNS = RunningTurn()
_OWNER_STOPS = RunningTurn(cancel_requested=True)
_PLATFORM_STOPS = RunningTurn(cancel_requested=True, stop_reason=_ACCESS)
_INTERRUPTED = RunningTurn(stop_reason=_CUT_SHORT)
#: Its container then stopped, which is added to the reason the turn has.
_STOPPED_AND_INTERRUPTED = RunningTurn(cancel_requested=True, stop_reason=f"{_ACCESS} {_CUT_SHORT}")
_TURNS = (_RUNS, _OWNER_STOPS, _PLATFORM_STOPS, _INTERRUPTED, _STOPPED_AND_INTERRUPTED)


# -- an end that was reported --------------------------------------------------


@pytest.mark.parametrize(
    ("turn", "state", "detail", "detail_if_lost"),
    [
        # Nobody but the owner stopped it: what its host says.
        (_RUNS, SUCCEEDED, "said", "said"),
        (_RUNS, FAILED, "said", "said"),
        (_RUNS, CANCELLED, "said", "said"),
        (_OWNER_STOPS, SUCCEEDED, "said", "said"),
        (_OWNER_STOPS, FAILED, "said", "said"),
        (_OWNER_STOPS, CANCELLED, "said", "said"),
        # The platform's reason is that of a turn which was cancelled, or which lost its chat.
        (_PLATFORM_STOPS, SUCCEEDED, "said", "said"),
        (_PLATFORM_STOPS, FAILED, "said", f"{_ACCESS} {CHAT_LOST}"),
        (_PLATFORM_STOPS, CANCELLED, _ACCESS, f"{_ACCESS} {CHAT_LOST}"),
        # A run that was cut short says so however it ends.
        (_INTERRUPTED, SUCCEEDED, _CUT_SHORT, _CUT_SHORT),
        (_INTERRUPTED, FAILED, _CUT_SHORT, f"{_CUT_SHORT} {CHAT_LOST}"),
        (_INTERRUPTED, CANCELLED, _CUT_SHORT, f"{_CUT_SHORT} {CHAT_LOST}"),
        *(
            (_STOPPED_AND_INTERRUPTED, state, f"{_ACCESS} {_CUT_SHORT}", detail_if_lost)
            for state, detail_if_lost in (
                (SUCCEEDED, f"{_ACCESS} {_CUT_SHORT}"),
                (FAILED, f"{_ACCESS} {_CUT_SHORT} {CHAT_LOST}"),
                (CANCELLED, f"{_ACCESS} {_CUT_SHORT} {CHAT_LOST}"),
            )
        ),
    ],
)
@pytest.mark.parametrize("terminals_left", [False, True])
def test_a_reported_end(
    turn: RunningTurn, state: str, detail: str, detail_if_lost: str, terminals_left: bool
) -> None:
    kept = finished(turn, state, "said", terminals_left=terminals_left, chat_lost=False)
    assert kept == Ending(state, detail, Goal.JUDGES, terminals_left=terminals_left)
    lost = finished(turn, state, "said", terminals_left=terminals_left, chat_lost=True)
    assert lost == Ending(
        state,
        detail_if_lost,
        Goal.JUDGES,
        terminals_left=terminals_left,
        chat_ends=CONTEXT_LOST,
    )


@pytest.mark.parametrize("state", TERMINAL_STATES)
def test_a_report_without_words_keeps_the_detail(state: str) -> None:
    turn = RunningTurn(detail="earlier")
    ending = finished(turn, state, None, terminals_left=False, chat_lost=False)
    assert ending.detail == "earlier"


@pytest.mark.parametrize("state", [QUEUED, RUNNING, "paused"])
def test_a_report_ends_the_turn(state: str) -> None:
    with pytest.raises(ValueError, match=state):
        finished(_RUNS, state, None, terminals_left=False, chat_lost=False)


# -- a claim that is handed back ----------------------------------------------


@pytest.mark.parametrize("turn", [_RUNS, RunningTurn(detail="earlier")])
def test_a_claim_handed_back_runs_again(turn: RunningTurn) -> None:
    assert handed_back(turn, checkpoint_lost=False) == Ending(QUEUED, turn.detail, Goal.WAITS)


def test_a_claim_handed_back_fails_without_its_checkpoint() -> None:
    assert handed_back(_RUNS, checkpoint_lost=True) == Ending(
        FAILED,
        "not run because the sandbox could not be restored",
        Goal.PAUSES,
        "the automatic round could not run: its sandbox could not be restored",
        chat_ends=CHECKPOINT_LOST,
    )


@pytest.mark.parametrize("checkpoint_lost", [False, True])
@pytest.mark.parametrize(("turn", "detail"), [(_OWNER_STOPS, None), (_PLATFORM_STOPS, _ACCESS)])
def test_a_claim_handed_back_is_cancelled_if_a_stop_waits(
    turn: RunningTurn, detail: str | None, checkpoint_lost: bool
) -> None:
    assert handed_back(turn, checkpoint_lost=checkpoint_lost) == Ending(
        CANCELLED,
        detail,
        Goal.PAUSES,
        "the automatic round was cancelled before it ran",
        terminals_left=True,
        chat_ends=CHECKPOINT_LOST if checkpoint_lost else None,
    )


# -- a lease that expired -----------------------------------------------------


_S, _A, _R, _N = Reached.SETTLED, Reached.ADMITTED, Reached.RESERVED, Reached.NOTHING


@pytest.mark.parametrize(
    ("settled", "admitted", "by_active_attempt"),
    [
        # What the membership names, and the answer if its active attempt is this one, another, none.
        ("turn", "turn", (_S, _S, _S)),
        ("turn", "other", (_S, _S, _S)),
        ("turn", None, (_S, _S, _S)),
        ("other", "turn", (_A, _A, _A)),
        ("other", "other", (_R, _N, _N)),
        ("other", None, (_R, _N, _N)),
        (None, "turn", (_A, _A, _A)),
        (None, "other", (_R, _N, _N)),
        (None, None, (_R, _N, _N)),
    ],
)
def test_how_far_a_turn_got(
    settled: str | None, admitted: str | None, by_active_attempt: tuple[Reached, ...]
) -> None:
    assert by_active_attempt == tuple(
        how_far(
            job_id="turn",
            attempt_id=7,
            admitted_job_id=admitted,
            last_settled_job_id=settled,
            active_attempt_id=active,
        )
        for active in (7, 8, None)
    )


@pytest.mark.parametrize(
    ("got", "failed", "cancelled"),
    [
        (
            Reached.RESERVED,
            "retained sandbox activation lease expired; context marked lost",
            "cancelled after an indeterminate retained Agent CLI turn",
        ),
        (
            Reached.ADMITTED,
            "retained Agent CLI turn became indeterminate after prompt admission",
            "cancelled after an indeterminate retained Agent CLI turn",
        ),
        (
            Reached.SETTLED,
            "Agent CLI context settled, but job finalization expired; the prompt was not replayed",
            "cancelled after the Agent CLI turn settled",
        ),
    ],
)
@pytest.mark.parametrize("attempts", [1, 3])
def test_an_expired_turn_that_may_have_run_ends(
    got: Reached, failed: str, cancelled: str, attempts: int
) -> None:
    chat_ends = None if got is Reached.SETTLED else CONTEXT_LOST
    for turn, state, detail in ((_RUNS, FAILED, failed), (_OWNER_STOPS, CANCELLED, cancelled)):
        assert lease_expired(turn, got, attempts=attempts, max_attempts=3) == Ending(
            state, detail, Goal.PAUSES, terminals_left=True, chat_ends=chat_ends
        )


@pytest.mark.parametrize(
    ("turn", "got", "detail"),
    [
        (_PLATFORM_STOPS, Reached.NOTHING, _ACCESS),
        (_PLATFORM_STOPS, Reached.RESERVED, f"{_ACCESS} {CHAT_LOST}"),
        (_PLATFORM_STOPS, Reached.ADMITTED, f"{_ACCESS} {CHAT_LOST}"),
        (_PLATFORM_STOPS, Reached.SETTLED, _ACCESS),
        (_INTERRUPTED, Reached.ADMITTED, f"{_CUT_SHORT} {CHAT_LOST}"),
        (_INTERRUPTED, Reached.SETTLED, _CUT_SHORT),
    ],
)
def test_an_expired_turn_says_why_it_was_stopped(
    turn: RunningTurn, got: Reached, detail: str
) -> None:
    assert lease_expired(turn, got, attempts=1, max_attempts=3).detail == detail


@pytest.mark.parametrize("attempts", [1, 3])
@pytest.mark.parametrize("state", TERMINAL_STATES)
def test_an_expired_turn_that_settled_ends_as_its_host_decided(state: str, attempts: int) -> None:
    for turn, detail in ((_RUNS, "said"), (_INTERRUPTED, _CUT_SHORT)):
        decided = replace(turn, outcome=SettledOutcome(state, "said"))
        ending = lease_expired(decided, Reached.SETTLED, attempts=attempts, max_attempts=3)
        assert ending == Ending(
            state, detail, Goal.JUDGES, terminals_left=True, events_missing=True
        )


def test_an_outcome_counts_only_for_a_settled_turn_that_nobody_stops() -> None:
    for turn, got in product(_TURNS, Reached):
        if got is Reached.SETTLED and not turn.cancel_requested:
            continue
        decided = replace(turn, outcome=SettledOutcome(SUCCEEDED, "said"))
        assert lease_expired(decided, got, attempts=1, max_attempts=3) == lease_expired(
            turn, got, attempts=1, max_attempts=3
        ), (turn, got)


def test_an_outcome_does_not_change_what_a_host_reports() -> None:
    decided = replace(_RUNS, outcome=SettledOutcome(SUCCEEDED, "said"))
    ending = finished(decided, FAILED, "said later", terminals_left=False, chat_lost=False)
    assert ending == Ending(FAILED, "said later", Goal.JUDGES)


@pytest.mark.parametrize("attempts", [1, 2, 3, 4])
def test_an_expired_turn_that_never_ran_has_three_tries(attempts: int) -> None:
    turn = RunningTurn(detail="earlier")
    ending = lease_expired(turn, Reached.NOTHING, attempts=attempts, max_attempts=3)
    if attempts < 3:
        assert ending == Ending(QUEUED, "earlier", Goal.WAITS)
    else:
        assert ending == Ending(
            FAILED, "exhausted 3 attempts (lease expired)", Goal.PAUSES, terminals_left=True
        )


# -- over all of them ---------------------------------------------------------


def test_only_a_turn_that_never_ran_and_that_nobody_stops_runs_again() -> None:
    for turn, got, attempts in product(_TURNS, Reached, (1, 2, 3)):
        ending = lease_expired(turn, got, attempts=attempts, max_attempts=3)
        again = got is Reached.NOTHING and not turn.cancel_requested and attempts < 3
        assert (ending.state == QUEUED) is again, (turn, got, attempts)
        assert ending.state in {QUEUED, *TERMINAL_STATES}
        # A turn that runs again leaves its goal, its chat and its terminals as they are.
        assert (ending.goal is Goal.WAITS) is again
        assert ending.terminals_left is not again
        assert (ending.chat_ends is not None) is got.loses_chat


# -- a turn that could not start -----------------------------------------------

#: For each reason but an absent sandbox manager: the attempt that fails the turn instead, if any,
#: and how long no host claims it otherwise.
_RETRIES = {
    # What a host says.
    "control_plane_unavailable": (3, 30),
    "sandbox_manager_timeout": (3, 30),
    "sandbox_stopped": (3, 30),
    "sandbox_out_of_processes": (5, 30),
    "sandbox_busy": (None, 30),
    "sandbox_disk_full": (None, 30),
    "sandbox_restore_failed": (None, 30),
    "sandbox_checkpoint_invalid": (None, 30),
    "source_stopped": (None, 30),
    "launch_failed": (None, 30),
    "a_reason_of_a_later_release": (None, 30),
    # What the control plane says itself.
    "claim_failed": (None, 30),
    "credential_unavailable": (None, 30),
    "host_not_online": (None, 0),
    "fork_in_progress": (None, 0),
}


@pytest.mark.parametrize(("reason", "last", "wait_s"), [(r, *v) for r, v in _RETRIES.items()])
def test_how_often_a_turn_that_could_not_start_is_tried_again(
    reason: str, last: int | None, wait_s: float
) -> None:
    for number, unserved in product(range(1, 9), range(4)):
        tries = Tries(attempt_no=number + unserved, unserved=unserved, unserved_s=5000.0)
        assert fails_instead(reason, tries) is (last is not None and number >= last)
        assert wait_before_retry(reason, tries) == wait_s


def test_a_refused_reservation_costs_no_wait() -> None:
    """A claim refuses the turn itself until the reason has passed."""
    refusals = ReservationDeferred.__subclasses__()
    assert refusals
    for refusal in refusals:
        assert wait_before_retry(refusal().type, Tries(attempt_no=1)) == 0  # type: ignore[call-arg]


def test_how_long_a_turn_goes_back_for_an_absent_sandbox_manager() -> None:
    """By how long it has been away, whatever the number of the attempt."""
    reason = "sandbox_manager_unavailable"
    waits = [wait_before_retry(reason, Tries(attempt_no=9, unserved=n)) for n in (0, 1, 2, 3, 4)]
    assert waits == [30, 60, 120, 240, 240]
    assert wait_before_retry(reason, Tries(attempt_no=5000, unserved=4999)) == 240
    for since_s, fails in ((0.0, False), (899.9, False), (900.0, True), (9000.0, True)):
        tries = Tries(attempt_no=40, unserved=39, unserved_s=since_s)
        assert fails_instead(reason, tries) is fails


def test_only_a_failure_for_want_of_its_manager_is_left_to_the_lease() -> None:
    refused = [
        (state, reached, stopped, answers)
        for state, reached, stopped, answers in product(
            sorted(TERMINAL_STATES), Reached, (True, False), (True, False)
        )
        if left_to_its_lease(state, reached, cancel_requested=stopped, manager_answers=answers)
    ]
    assert refused == [(FAILED, Reached.NOTHING, False, False)]


# -- turns that wait in the queue ---------------------------------------------


@pytest.mark.parametrize(
    ("ending", "expected"),
    [
        (
            stopped_in_queue(),
            Ending(
                CANCELLED,
                None,
                Goal.PAUSES,
                "the automatic round was cancelled before it ran",
                terminals_left=True,
            ),
        ),
        (called_off(), Ending(CANCELLED, None, Goal.LEFT_TO_CALLER, terminals_left=True)),
        (
            context_lost(CONTEXT_LOST),
            Ending(
                FAILED,
                "not run because an earlier turn lost the retained sandbox context",
                Goal.PAUSES_WITH_CHAT,
                "no round can run because an earlier turn lost the retained sandbox context",
                chat_ends=CONTEXT_LOST,
            ),
        ),
        (
            context_found_lost(),
            Ending(
                FAILED,
                "not run because the chat's sandbox was lost",
                Goal.PAUSES_WITH_CHAT,
                "the conversation's session is gone; it cannot be resumed from a transcript",
                chat_ends=SANDBOX_LOST,
            ),
        ),
    ],
    ids=["stopped", "called-off", "context-lost", "context-found-lost"],
)
def test_a_turn_that_ends_in_the_queue(ending: Ending, expected: Ending) -> None:
    assert ending == expected
