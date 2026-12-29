"""Attempts and their spans as the API returns them."""

from __future__ import annotations

from datetime import timedelta
from typing import get_type_hints

import pytest
from tests.support.trajectories import NOON, attempt, totals, trajectory_of

from cloud_agent.api._trajectory_views import trajectory_fields
from cloud_agent.schemas.trajectory import AgentAttemptTrajectory, SpanFacts
from cloud_agent_shared.trajectory.facts import FACTS, known_facts
from cloud_agent_shared.trajectory.records import ATTEMPT
from cloud_agent_shared.trajectory.spans import Span

_EXAMPLES = {int: 1, bool: True, str: "a", list[int]: [1]}


def test_the_api_names_every_fact_with_the_type_that_is_stored() -> None:
    declared = get_type_hints(SpanFacts)

    assert set(declared) == set(FACTS) - {"member_window"}
    for name, type_ in declared.items():
        assert known_facts({name: _EXAMPLES[type_]}) == {name: _EXAMPLES[type_]}, name


@pytest.mark.parametrize(
    ("state", "status", "standing"),
    [
        ("open", "running", "open"),
        ("open", "finished", "left"),
        ("open", "superseded", "lost"),
        ("open", "aborted", "lost"),
        ("done", "running", "done"),
        ("failed", "finished", "failed"),
        ("stopped", "superseded", "stopped"),
    ],
)
def test_a_span_that_did_not_end_stands_as_its_attempt_ended(state, status, standing) -> None:
    span = Span(no=1, kind="tool", state=state)
    trajectory = trajectory_of(span, status=status)

    assert trajectory.standing(span) == standing
    [shown] = AgentAttemptTrajectory(**trajectory_fields(trajectory)).spans
    assert shown.state == standing


def test_the_attempts_own_span_is_done_once_the_attempt_finished() -> None:
    own = Span(no=ATTEMPT, kind="attempt")
    stands = {
        status: trajectory_of(own, status=status).standing(own)
        for status in ("running", "finished", "superseded")
    }
    assert stands == {"running": "open", "finished": "done", "superseded": "lost"}


def test_the_owner_is_not_shown_what_only_admins_are() -> None:
    facts = {"process_events_lost": 0, "member_window": {"measurement_id": "measured-1"}}
    trajectory = trajectory_of(Span(no=ATTEMPT, kind="attempt", facts=facts))

    [shown] = AgentAttemptTrajectory(**trajectory_fields(trajectory)).spans

    assert shown.facts == {"process_events_lost": 0}


@pytest.mark.parametrize(
    ("finished_at", "duration_ms"),
    [
        (None, None),
        (NOON + timedelta(microseconds=1_999), 1),
        (NOON - timedelta(seconds=1), 0),
    ],
    ids=["running", "whole milliseconds", "a clock that went back"],
)
def test_how_long_an_attempt_ran(finished_at, duration_ms) -> None:
    assert attempt(finished_at=finished_at).duration_ms == duration_ms


@pytest.mark.parametrize(
    ("sums", "tools_ms", "exact"),
    [
        (None, None, False),
        (totals(), 0, False),
        (totals(tool_calls=1, tools_ms=9, tools_exact=True), 9, True),
        (totals(tool_calls=2, tools_ms=9, untimed_tool_calls=1), None, False),
    ],
    ids=["no spans", "no calls", "measured", "a call that never returned"],
)
def test_how_long_the_tools_of_an_attempt_ran(sums, tools_ms, exact) -> None:
    ran = attempt(totals=sums)
    assert (ran.tools_ms, ran.tools_exact) == (tools_ms, exact)
