"""An opened model request: what of its texts is listed, and what its CLI and the meter said."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.context_values import answer, mark, requests_of, turn

from cloud_agent.context import context_request
from cloud_agent.context.context_prefix import main_prefix, read_prefixes
from cloud_agent.context.context_request import (
    RequestComposition,
    assemble_request,
    inventory_snapshot,
    measured_prefix,
)
from cloud_agent.domain.conversation_context import (
    CarriedText,
    CarriedTexts,
    LeftOut,
    RequestContext,
)
from cloud_agent_shared.request_prefix import measure

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.domain.conversation_context import (
        ContextMark,
        ContextRequest,
        ConversationTurn,
    )

_PLAIN = CarriedText(
    attempt_id=1,
    no=1,
    side="output",
    place=1,
    compactions=0,
    category="assistant",
    tokens=1,
    chars=4,
    cut=False,
    platform=False,
    name=None,
)


def _opened(
    turns: Sequence[ConversationTurn],
    answers: Sequence[ContextRequest],
    marks: Sequence[ContextMark] = (),
    *,
    index: int = -1,
    texts: Sequence[CarriedText] = (),
    previews: Mapping[str, str] | None = None,
) -> RequestComposition:
    """One of the ``answers``, the last if nothing else is said, with ``texts`` of attempt 1."""
    requests = requests_of(turns, answers, marks)
    index %= len(answers)
    request = requests[index]
    return assemble_request(
        RequestContext(
            index=index,
            carried=CarriedTexts(
                requests=requests,
                sources={index: requests.conversation.sources_of(request)},
                texts={(1, 0): texts},
                capped=False,
            ),
            previews=previews or {},
            left_out=LeftOut(compacted=0, superseded_attempts=0, subagent=0, this_request_output=0),
            marks=[each for each in marks if each.attempt_id == request.attempt_id],
        )
    )


def test_the_largest_texts_are_listed_at_their_place_and_all_are_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(context_request, "MAX_REQUEST_ENTRIES", 3)
    texts = [
        _PLAIN._replace(no=2, tokens=7, chars=28, cut=True),
        _PLAIN._replace(no=3, category="inject", tokens=50, platform=True),
        _PLAIN._replace(no=4, category="tool_results", tokens=90, chars=360, name="n" * 300),
        _PLAIN._replace(no=5, tokens=10, chars=40),
        _PLAIN._replace(no=6, tokens=7, chars=20),
    ]
    previews = {"j1": "  Fix\n\n the bug ", "1:5:output": "word " * 100}
    opened = _opened([turn(1, 1)], [answer(1, 9, 200)], texts=texts, previews=previews)
    rebuilt = opened.reconstructed
    # Of the two with 10 tokens the earlier comes first.
    assert [(each.position, each.span_id, each.tokens) for each in rebuilt.entries] == [
        (2, "1:4", 90),
        (0, None, 10),
        (3, "1:5", 10),
    ]
    assert [each.preview for each in rebuilt.entries] == ["", "Fix the bug", ("word " * 40)]
    assert [each.name for each in rebuilt.entries] == ["n" * 200, None, None]
    assert rebuilt.entries_omitted == 2
    counted = {
        each.key: (each.entries, each.tokens, each.chars, each.truncated_entries)
        for each in rebuilt.categories
    }
    assert counted == {
        "user": (1, 10, 40, 0),
        "assistant": (3, 24, 88, 1),
        "tool_results": (1, 90, 360, 0),
    }
    # What the platform wrapped the prompt in is no recorded text, and has a figure of its own.
    assert [(each.key, each.tokens) for each in opened.platform] == [("inject", 50)]


def test_an_opened_request_says_what_it_carried_that_is_not_stored_here() -> None:
    turns = [turn(1, 1, copied=True), turn(2, 2), turn(3, 3), turn(4, copied=True)]
    answers = [answer(2, 1, 50), answer(3, 1, 60)]
    [first, second] = [_opened(turns, answers, index=index).reconstructed for index in (0, 1)]
    assert (first.copied_turns, first.boundary) == (1, None)
    # Its own turn is the newest that it could have carried.
    assert second.copied_turns == 1
    compacted = _opened(turns, answers, [mark(2, 5, "compact_boundary")]).reconstructed
    assert compacted.boundary is not None
    assert compacted.boundary.turn_no == 2


@pytest.mark.parametrize(
    ("runtime", "state", "attempts", "status"),
    [
        ("codex", "succeeded", (1,), "not_offered"),
        ("pi", "running", (1,), "not_offered"),
        ("opencode", "running", (1,), "pending"),
        ("opencode", "succeeded", (1,), "not_collected"),
        ("claude-code", "failed", (1,), "not_settled"),
        ("claude-code", "cancelled", (1,), "not_settled"),
        # Another attempt took over, whatever became of the turn.
        ("kilo", "succeeded", (1, 2), "not_settled"),
    ],
)
def test_without_an_account_by_the_cli_the_request_says_why(
    runtime: str, state: str, attempts: tuple[int, ...], status: str
) -> None:
    opened = _opened([turn(1, *attempts, runtime=runtime, state=state)], [answer(1, 1, 5)])
    assert (opened.native, opened.native_relation) == (None, None)
    assert opened.native_status == status


def test_the_clis_own_account_is_the_last_one_before_the_request() -> None:
    turns = [turn(1, 1, runtime="opencode")]
    marks = [
        mark(1, 1, "compaction_start"),
        mark(1, 2, "context_snapshot", snapshot={"status": "ok", "source": "older"}),
        mark(1, 4, "context_snapshot", snapshot={"source": "opencode_session_messages"}),
        mark(1, 7, "compaction_start"),
        mark(1, 9, "context_snapshot", snapshot={"status": "ok", "source": "newer"}),
    ]
    answers = [answer(1, no, 5) for no in (3, 5, 6, 8)]
    told = []
    for index in range(len(answers)):
        opened = _opened(turns, answers, marks, index=index)
        assert opened.native is not None
        assert opened.native_relation is not None
        relation = opened.native_relation
        told.append(
            (
                opened.native["source"],
                opened.native_status,
                relation.requests_before,
                relation.compacted_since,
            )
        )
    messages = "opencode_session_messages"
    assert told == [
        ("older", "ok", 0, False),
        # An account that does not say how it went is not taken for a good one.
        (messages, "unknown", 0, False),
        (messages, "unknown", 1, False),
        (messages, "unknown", 2, True),
    ]


def test_claude_codes_account_names_what_it_offered_and_no_sizes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = {
        "tools": ["Bash", 5, "mcp__github__search_code", "mcp__broken", "Read"],
        "mcp_servers": [{"name": "github", "status": "connected"}, "none"],
    }
    opened = _opened([turn(1, 1)], [answer(1, 2, 5)], [mark(1, 1, "init", harness=harness)])
    native = opened.native
    assert native is not None
    assert (opened.native_status, native["token_basis"]) == ("ok", "names_only")
    assert [
        (each["label"], each["category"], each.get("source")) for each in native["entries"]
    ] == [
        ("Bash", "tool_definitions", None),
        ("mcp__github__search_code", "mcp_tools", "github"),
        ("mcp__broken", "tool_definitions", None),
        ("Read", "tool_definitions", None),
    ]
    assert {each["tokens"] for each in (*native["entries"], *native["categories"])} == {None}
    assert {each["key"]: each.get("entries") for each in native["categories"]} == {
        "tool_definitions": 3,
        "mcp_tools": 1,
        # The CLI says nothing of these.
        "system_prompt": None,
        "instructions": None,
        "skills": None,
    }
    assert [each["key"] for each in native["categories"] if each["exposed"]] == [
        "tool_definitions",
        "mcp_tools",
    ]
    assert native["mcp_servers"] == [{"name": "github", "status": "connected"}]
    monkeypatch.setattr(context_request, "MAX_REQUEST_ENTRIES", 1)
    few = inventory_snapshot(harness)
    assert (len(few["entries"]), few["entries_omitted"]) == (1, 3)


def _measured(system: str, *tools: str) -> dict[str, Any]:
    """What the sandbox's meter reports of a request with this system prompt and these tools."""
    body = {"system": system, "tools": [{"name": name, "x": "y" * 40} for name in tools]}
    told = measure("anthropic_messages", body, mode="passthrough")
    assert told is not None
    return told


def test_the_measured_prefix_is_that_of_the_conversations_own_agent() -> None:
    title = _measured("Write a title")
    agent = _measured("You are a coding agent. 你好" * 10, "Bash", "Read", "Edit")
    delegated = _measured("You explore.", "Read")
    told = [title, agent, delegated, agent, "malformed", {**agent, "fp": None}]
    told.append({**_measured("Other", "Bash"), "system": {"chars": -1, "ascii": 0, "cjk": 0}})
    prefixes = read_prefixes(told)
    assert [prefix.fingerprint for prefix in prefixes] == [
        each["fp"] for each in (title, agent, delegated)
    ]
    # The first that offers tools: titles have none, and a subagent comes later.
    prefix = measured_prefix(prefixes)
    assert prefix is not None
    assert (prefix.system_chars, prefix.system_parts) == (260, 1)
    # 240 ASCII characters and 20 that are a token each.
    assert prefix.system_tokens == 80
    assert (prefix.tool_count, len(prefix.tools), prefix.tools_omitted) == (3, 3, 0)
    # Each tool is 62 ASCII characters long, and three together are 186 with nothing rounded.
    assert {(tool.label, tool.chars, tool.tokens) for tool in prefix.tools} == {
        ("Bash", 62, 16),
        ("Read", 62, 16),
        ("Edit", 62, 16),
    }
    assert prefix.tool_tokens == 47
    assert prefix.other_prefixes == 2
    # The overview reads the sizes only, so the names are left out and counted.
    unnamed = measured_prefix(read_prefixes([{**agent, "entries": None}]))
    assert unnamed is not None
    assert (unnamed.tools, unnamed.tools_omitted, unnamed.tool_count) == ([], 3, 3)
    only_title = main_prefix(read_prefixes([title]))
    assert only_title is not None
    assert only_title.fingerprint == title["fp"]
    assert measured_prefix(read_prefixes(["malformed"])) is None


def test_an_opened_request_has_the_prefix_of_its_attempt() -> None:
    marks = [mark(1, 1, "request_prefix", prefix=_measured("Go", "Bash"))]
    marks.append(mark(2, 1, "request_prefix", prefix=_measured("Go", "Bash", "Read")))
    turns, answers = [turn(1, 1), turn(2, 2), turn(3, 3)], [answer(no, 2, 5) for no in (1, 2, 3)]
    counts = []
    for index in range(3):
        prefix = _opened(turns, answers, marks, index=index).prefix
        counts.append(None if prefix is None else prefix.tool_count)
    assert counts == [1, 2, None]
