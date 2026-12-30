"""How a stage of a startup stands, whose it is, and which startups a sample takes."""

from __future__ import annotations

from typing import get_args

import pytest
from tests.support.trajectories import trajectory_of

from cloud_agent.domain.startups import ATTEMPT_STATUSES, recorded_as, stage_part
from cloud_agent.domain.trajectory import stage_standing
from cloud_agent.schemas.admin_startups import StartupState
from cloud_agent.storage.repositories.admin.startups import _one_in
from cloud_agent_shared.trajectory.records import State
from cloud_agent_shared.trajectory.spans import Span
from cloud_agent_shared.trajectory.stages import STAGE_NAMES


@pytest.mark.parametrize("status", ["finished", "superseded", "aborted"])
def test_a_stage_still_open_when_its_attempt_is_over_was_lost(status: str) -> None:
    """Unlike a command left in the background, which goes on after a turn that finished."""
    stage, command = (Span(no=no, kind=kind) for no, kind in ((1, "stage"), (2, "tool")))
    trajectory = trajectory_of(stage, command, status=status)

    assert trajectory.standing(stage) == stage_standing("open", status) == "lost"
    assert trajectory.standing(command) == ("left" if status == "finished" else "lost")


def test_a_stage_of_a_running_attempt_is_under_way() -> None:
    stage = Span(no=1, kind="stage")
    assert trajectory_of(stage, status="running").standing(stage) == "open"


def test_a_filter_by_state_reads_exactly_the_stages_that_stand_so() -> None:
    """Every stored state of every attempt is under one filter, the one that it is shown as."""
    selected = [
        (stored, status, standing)
        for standing in get_args(StartupState)
        for stored, statuses in [recorded_as(standing)]
        for status in statuses
    ]

    assert sorted((stored, status) for stored, status, _ in selected) == sorted(
        (stored, status) for stored in get_args(State.__value__) for status in ATTEMPT_STATUSES
    )
    for stored, status, standing in selected:
        assert stage_standing(stored, status) == standing


def test_only_what_ran_inside_a_call_to_the_sandbox_manager_is_its_own() -> None:
    managed = {name for name in STAGE_NAMES if stage_part(name) == "sandbox_manager"}
    assert managed == {"supervisor_acquire", "resident_start"}
    assert stage_part(None) == "runner"


def test_a_sample_takes_each_of_several_agents_that_start_in_rotation() -> None:
    attempts = range(1, 120_001)
    sample = _one_in(40, attempts)

    assert 2_800 < len(sample) < 3_200
    for agent in range(8):
        assert sum(number % 8 == agent for number in sample) > 300
    assert _one_in(40, attempts) == sample
    assert _one_in(1, attempts) == list(attempts)
