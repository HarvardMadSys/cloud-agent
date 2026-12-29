"""What an attempt's events count: each model call once, and nothing that was not told."""

from __future__ import annotations

from typing import Any

import pytest
from tests.support.usage import reported_tokens

from cloud_agent.domain.attempt_totals import TokenCounts
from cloud_agent.domain.execution import ReportedEvent


def _call(usage: dict[str, Any], **payload: Any) -> ReportedEvent:
    return ReportedEvent("usage", {"usage": usage, **payload})


def _result(usage: dict[str, int]) -> ReportedEvent:
    return ReportedEvent("lifecycle", {"phase": "result", "usage_scope": "attempt", "usage": usage})


def _prompt(runtime: str, *events: ReportedEvent) -> int | None:
    return reported_tokens(runtime, events).prompt_tokens


def test_the_blocks_of_one_response_count_once_with_the_highest_output_told():
    """Content blocks share an id; different responses can have equal counts."""
    events = [
        ReportedEvent(
            kind,
            {"usage_id": response_id, "usage": {"input_tokens": 100, "output_tokens": output}},
        )
        for kind, response_id, output in [
            ("thinking", "a", 0),
            ("message", "a", 5),
            ("tool_use", "a", 10),
            ("tool_use", "a", 5),
            ("message", "b", 10),
        ]
    ]
    tokens = reported_tokens("claude-code", events)
    assert (tokens.input_tokens, tokens.output_tokens) == (200, 20)


def test_each_result_counts_in_place_of_the_calls_since_the_one_before():
    """A turn that waits for a background agent has a result before the agent's calls."""

    def call(usage_id: str, tokens: int) -> ReportedEvent:
        return _call({"input_tokens": tokens, "output_tokens": 0}, usage_id=usage_id)

    events = [
        call("a", 100),
        _result({"input_tokens": 110, "output_tokens": 7}),
        call("b", 1000),
        _result({"input_tokens": 1010, "output_tokens": 3}),
        call("c", 5),
    ]
    read = [reported_tokens("claude-code", events[:end]) for end in range(1, len(events) + 1)]
    counts = [(tokens.input_tokens, tokens.output_tokens) for tokens in read]
    assert counts == [(100, 0), (110, 7), (1110, 7), (1120, 10), (1125, 10)]


def test_cached_input_is_added_where_the_runtime_counts_it_apart():
    counters = {"input_tokens": 100, "cache_read_tokens": 200, "cache_write_tokens": 30}
    assert _prompt("claude-code", _call(counters, usage_id="same")) == 330
    # Codex's input has the cached part.
    codex = {"input_tokens": 400, "cache_read_tokens": 250, "cache_write_tokens": 0}
    assert _prompt("codex", _call(codex)) == 400


def test_an_input_of_zero_beside_the_cache_is_a_count():
    whole = _result({"input_tokens": 0, "cache_read_tokens": 200, "cache_write_tokens": 30})
    assert _prompt("claude-code", _call({"input_tokens": 100}, usage_id="response"), whole) == 230


@pytest.mark.parametrize(("runtime", "prompt"), [("claude-code", 300), ("muse", None)])
def test_all_the_input_is_what_is_told_of_it_and_unknown_for_an_unchecked_runtime(runtime, prompt):
    call = _call({"input_tokens": 100, "cache_read_tokens": 200})
    tokens = reported_tokens(runtime, [call])
    assert (tokens.prompt_tokens, tokens.input_tokens) == (prompt, 100)


@pytest.mark.parametrize("runtime", ["claude-code", "codex"])
def test_a_call_that_does_not_say_its_input_leaves_all_the_input_unknown(runtime):
    whole = {"input_tokens": 100, "cache_read_tokens": 200, "cache_write_tokens": 30}
    tokens = reported_tokens(runtime, [_call(whole), _call({"output_tokens": 20})])
    assert (tokens.prompt_tokens, tokens.input_tokens, tokens.output_tokens) == (None, 100, 20)


@pytest.mark.parametrize(
    "event",
    [
        ReportedEvent("raw", {"text": "a line of the terminal"}),
        _call({"tokens_we_do_not_know": 999}),
        _call({"input_tokens": True, "prompt_tokens": -1, "output_tokens": "9"}),
    ],
    ids=["none told", "unknown names", "no counts"],
)
def test_what_was_not_told_is_unknown_and_not_zero(event):
    assert reported_tokens("codex", [event]) == TokenCounts()


def test_an_output_of_zero_is_believed_only_if_nothing_was_written():
    """Some CLIs say 0 when the answer they wrote out told no counts."""
    nothing = {"input_tokens": 58_000, "output_tokens": 0}
    wrote = ReportedEvent("message", {"text": "Here is the summary.", "usage": nothing})
    called = ReportedEvent("tool_use", {"name": "Bash", "id": "t1", "usage": nothing})
    outputs = [reported_tokens("claude-code", [event]).output_tokens for event in (wrote, called)]
    assert outputs == [None, 0]
