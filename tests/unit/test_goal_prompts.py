"""The two prompts a goal adds: the per-turn preamble, and an automatic round."""

from __future__ import annotations

from cloud_agent.application.goals.prompts import (
    REPORT_INSTRUCTIONS,
    prompt_with_goal,
    render_round_prompt,
)

#: A goal the owner never bounded, which is what the product creates.
ACTIVE = {
    "objective": "make `pytest` pass",
    "state": "active",
    "rounds_used": 2,
    "max_rounds": None,
}
#: The same goal, for the owner who stated a number themselves.
BOUNDED = {**ACTIVE, "max_rounds": 10}


def test_a_goal_that_is_not_active_adds_nothing():
    """A preamble promising a judgement the platform will not make is worse than none."""
    for state in ("paused", "complete"):
        assert prompt_with_goal("fix it", {**ACTIVE, "state": state}) == "fix it"


def test_the_preamble_goes_first_and_carries_the_report_block():
    prompt = prompt_with_goal("fix it", ACTIVE)
    assert prompt.startswith("<conversation_goal>\n")
    assert prompt.endswith("\n\nfix it")
    assert REPORT_INSTRUCTIONS in prompt
    assert '"make `pytest` pass"' in prompt
    # Rounds run is a fact; a total is not, because there is not one.
    assert "Automatic rounds run so far: 2" in prompt
    assert "2/10" not in prompt
    assert "the user allows" not in prompt


def test_the_report_instructions_name_the_fence_and_its_schema():
    assert "```cloud-agent-goal-report" in REPORT_INSTRUCTIONS
    assert '"outcome":"complete"' in REPORT_INSTRUCTIONS
    assert '"version":1' in REPORT_INSTRUCTIONS
    assert "needs_input" in REPORT_INSTRUCTIONS


def test_the_report_instructions_never_name_a_tool_or_the_old_convention():
    """The report is the model's own final message; no runtime needs a tool for it."""
    for forbidden in ("GOAL_STATUS", "report_goal", "get_goal", "tool call"):
        assert forbidden not in REPORT_INSTRUCTIONS


def test_an_objective_with_quotes_stays_one_line():
    prompt = prompt_with_goal("x", {**ACTIVE, "objective": 'say "hi"\nthen stop'})
    objective_line = prompt.splitlines()[1]
    assert objective_line.startswith("Objective: ")
    assert "\n" not in objective_line.removeprefix("Objective: ")


def test_a_stated_bound_is_named_and_an_absent_one_is_not():
    """The model is told a limit exactly when the owner set one."""
    assert "of at most 10 the user allows" in prompt_with_goal("x", BOUNDED)
    assert "the user allows" not in prompt_with_goal("x", ACTIVE)


def test_a_work_round_names_its_number_and_what_the_last_turn_reported():
    prompt = render_round_prompt(
        objective="make `pytest` pass",
        round_number=3,
        max_rounds=10,
        previous="two tests still fail",
    )
    assert '<goal_round kind="work" round="3" of="10">' in prompt
    assert "What the previous turn reported: two tests still fail" in prompt
    assert "as authoritative" in prompt
    assert REPORT_INSTRUCTIONS in prompt
    assert prompt.endswith("</goal_round>")


def test_only_an_automatic_round_is_told_to_ask_no_question():
    """A question holds the turn, and only the owner's own message says that they are there."""
    told = "do not ask the user a question"
    assert told in render_round_prompt(objective="ship it", round_number=1, max_rounds=None)
    assert told not in prompt_with_goal("fix it", ACTIVE)


def test_a_round_of_an_unbounded_goal_names_no_total():
    """Round 90 of nothing is still a round: no `of=` attribute at all."""
    prompt = render_round_prompt(objective="ship it", round_number=90, max_rounds=None)
    assert '<goal_round kind="work" round="90">' in prompt
    assert 'of="' not in prompt
