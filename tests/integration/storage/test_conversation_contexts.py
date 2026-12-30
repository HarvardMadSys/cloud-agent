"""What is read of a conversation's context: which texts and requests count, and who may read them.

``test_random_conversations.py`` holds the figures to a count by hand. These are the single rules, on
conversations of a few records.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.support.attempt_ledger import read_events
from tests.support.conversations import (
    BASE,
    OTHER,
    OWNER,
    add_attempt,
    add_thread,
    add_turn,
    asked,
    conversation,
    done,
    events,
    view_of,
)

from cloud_agent.context import context_view
from cloud_agent.context.context_dna import window_bands
from cloud_agent.context.context_request import assemble_request
from cloud_agent.domain.attempt_timing import AttemptTiming
from cloud_agent.storage.repositories import conversation_contexts
from cloud_agent_shared.text_tokens import size_of
from cloud_agent_shared.trajectory.records import End, Grow, Note, Open

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]
RECORDED = sorted((Path(__file__).parents[2] / "fixtures" / "trajectory_events").glob("*.json"))


def _at(milliseconds: int):
    return BASE + timedelta(milliseconds=milliseconds)


async def test_a_request_is_an_answer_that_is_over_or_whose_size_is_known(
    ledger_db, ledger_store
) -> None:
    records = [
        asked(1, 100),
        asked(2),
        Open(no=3, kind="answer", facts={"prompt_tokens": 300}),
        Open(no=4, kind="answer"),
        End(no=4, state="failed", facts={"prompt_tokens": 400}),
        # These broke off, or go on, and nothing says yet that the model got them.
        Open(no=5, kind="answer", state="failed"),
        Open(no=6, kind="answer", state="stopped"),
        Open(no=7, kind="answer"),
        done(8, "tool", name="Task"),
        asked(9, 900, agent=8, parent=8),
        asked(10),
    ]
    [job], [attempt] = await conversation(ledger_db, ledger_store, [records])
    view = await view_of(ledger_store, job)
    assert [
        (point.span_id, point.prompt_tokens, point.delta_tokens) for point in view.requests
    ] == [
        (f"{attempt}:1", 100, None),
        (f"{attempt}:2", None, None),
        (f"{attempt}:3", 300, None),
        (f"{attempt}:4", 400, 100),
        (f"{attempt}:10", None, None),
    ]
    assert (view.main_requests, view.subagent_requests) == (5, 1)
    assert (view.latest.point.span_id, view.peak.span_id) == (f"{attempt}:4", f"{attempt}:4")


async def test_a_request_without_a_window_has_the_last_one_that_its_agent_was_told(
    ledger_db, ledger_store
) -> None:
    records = [
        asked(1, 100),
        asked(2, 200, facts={"context_window": 200_000}),
        asked(3, 300, facts={"context_window": 128_000}),
        asked(4, 400),
        done(5, "tool", name="Task"),
        asked(6, 50, agent=5, parent=5, facts={"context_window": 32_000}),
    ]
    [job], _ = await conversation(ledger_db, ledger_store, [records])
    windows = [point.context_window for point in (await view_of(ledger_store, job)).requests]
    assert windows == [128_000, 200_000, 128_000, 128_000]


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        pytest.param([done(1, "message", input="Go on")], ["user"], id="the owner, meanwhile"),
        pytest.param([done(1, "text", output="I look")], ["assistant"], id="an answer"),
        pytest.param([done(1, "thinking", output="Hm")], ["reasoning"], id="reasoning"),
        pytest.param(
            [Open(no=1, kind="text", state="failed", output="I lo")],
            ["assistant"],
            id="an answer that broke off",
        ),
        pytest.param([Open(no=1, kind="text"), Grow(no=1, text="I lo")], [], id="one that goes on"),
        pytest.param(
            [Open(no=1, kind="tool", name="Bash", input="ls"), End(no=1, output="a.txt")],
            ["tool_calls", "tool_results"],
            id="a call and its result",
        ),
        pytest.param(
            [Open(no=1, kind="tool", name="Bash", input="ls"), Grow(no=1, text="a.t")],
            ["tool_calls"],
            id="a call that did not return",
        ),
        pytest.param(
            [done(1, "tool", name="ApplyPatch", input={"path": "a"}, output="ok")],
            ["tool_calls", "tool_results"],
            id="a call told of once it was over",
        ),
        pytest.param(
            [
                Open(no=1, kind="tool", name="Bash", input="make"),
                Grow(no=1, text="In the background"),
                Note(no=1, facts={"returned_ms": 9}),
            ],
            ["tool_calls", "tool_results"],
            id="a call whose work goes on",
        ),
        pytest.param(
            [done(1, "event", name="tool_result", output="late")],
            ["tool_results"],
            id="a result without its call",
        ),
        pytest.param(
            [done(1, "event", name="context_injection", output="Remember")],
            ["inject"],
            id="what the CLI added",
        ),
        pytest.param(
            [
                Open(no=1, kind="event", name="context_injection"),
                End(no=1, state="failed", output="Remember"),
            ],
            [],
            id="what it failed to add",
        ),
        pytest.param(
            [
                done(1, "tool", name="Skill"),
                done(2, "event", name="context_injection", output="How to review", parent=1),
            ],
            ["skill"],
            id="a skill that the agent opened",
        ),
        pytest.param(
            [
                done(1, "event", name="platform_skills", facts={"output_chars": 40}),
                done(2, "event", name="platform_memory", facts={"output_chars": 40}),
            ],
            ["skill", "inject"],
            id="what the platform wrapped the prompt in",
        ),
        pytest.param(
            [done(1, "event", name="compaction_summary", output="So far")],
            ["summary"],
            id="a summary",
        ),
        pytest.param([done(1, "event", name="warning", output="Low disk")], [], id="a notice"),
        pytest.param(
            [
                done(1, "tool", name="Task", input="Look into it"),
                done(2, "text", output="I do", agent=1, parent=1),
                done(3, "tool", name="Read", input="a", output="b", agent=1, parent=1),
            ],
            ["tool_calls"],
            id="a subagent's own texts",
        ),
    ],
)
async def test_what_a_request_carried_by_what_it_is_to_the_model(
    ledger_db, ledger_store, records, expected
) -> None:
    turn = [[*records, asked(9, 100)]]
    [job], _ = await conversation(ledger_db, ledger_store, turn)
    read = await ledger_store.conversation_contexts.carried(job, user_id=OWNER, first=0, last=0)
    [request] = window_bands(read).requests
    assert [category for _, category, _ in request.items] == ["user", *expected]


async def test_a_text_that_is_told_whole_after_the_turn_was_carried_from_when_it_began(
    ledger_db, ledger_store
) -> None:
    turn = [
        asked(1, 100),
        Open(no=2, kind="text", parent=1),
        asked(3, 200),
        End(no=2, output="I look"),
        asked(4, 300),
    ]
    [job], _ = await conversation(ledger_db, ledger_store, [turn])
    read = await ledger_store.conversation_contexts.carried(job, user_id=OWNER, first=0, last=2)
    carried = [[kind for _, kind, _ in asks.items] for asks in window_bands(read).requests]
    assert carried == [["user"], ["user", "assistant"], ["user", "assistant"]]


@pytest.mark.parametrize(
    ("records", "empties"),
    [
        ([done(2, "event", name="compact_boundary")], True),
        ([Open(no=2, kind="event", name="compaction_start"), End(no=2)], True),
        ([Open(no=2, kind="event", name="compaction_start"), End(no=2, state="failed")], False),
        ([Open(no=2, kind="event", name="compaction_start"), End(no=2, state="stopped")], False),
        ([Open(no=2, kind="event", name="compaction_start")], False),
        (
            [
                Open(no=2, kind="tool", name="Task"),
                done(3, "event", name="compact_boundary", agent=2, parent=2),
            ],
            False,
        ),
    ],
    ids=["told of", "completed", "failed", "stopped", "going on", "of a subagent"],
)
async def test_only_a_completed_compaction_empties_the_context(
    ledger_db, ledger_store, records, empties
) -> None:
    turn = [[done(1, "text", output="Before"), *records, asked(9, 100)]]
    [job], _ = await conversation(ledger_db, ledger_store, turn)
    view = await view_of(ledger_store, job)
    [point] = view.requests
    assert point.after_compaction is empties
    assert (sum(point.categories) == 0) is empties
    assert view.event_counts["compaction"] == empties


async def test_a_step_lasts_to_the_next_request_or_to_the_last_thing_recorded(
    ledger_db, ledger_store
) -> None:
    first = [
        asked(1, 100, at=_at(0), duration_ms=400),
        Open(no=2, kind="tool", name="Task", at=_at(400)),
        # A subagent's requests are steps of its own.
        asked(3, 50, at=_at(600), agent=2, parent=2),
        End(no=2, at=_at(1500)),
        asked(4, 200, at=_at(2000), duration_ms=100),
        done(5, "text", output="Done", at=_at(2050), duration_ms=700),
        # What a turn started can run on for hours.
        done(6, "process", name="serve", at=_at(2060), duration_ms=9_000_000),
    ]
    unknown = [asked(1, 300), asked(2, 400, at=_at(5000)), asked(3, 500, at=_at(4000))]
    [job, _], _ = await conversation(ledger_db, ledger_store, [first], [unknown])
    steps = [point.step_ms for point in (await view_of(ledger_store, job)).requests]
    # One without a time has no length, and a clock that went back makes none below 0.
    assert steps == [2000, 750, None, 0, 1000]


async def test_the_time_of_each_attempt_is_told_apart(ledger_db, ledger_store) -> None:
    first = [
        asked(1, at=_at(0), duration_ms=1000),
        done(2, "thinking", output="Hm", at=_at(0), duration_ms=400),
        done(3, "text", output="I look", at=_at(500), duration_ms=300),
        done(4, "tool", at=_at(1000), duration_ms=2000, facts={"written_ms": 100}),
        # They overlap, so together they took 3 s.
        done(5, "tool", at=_at(2000), duration_ms=5000, facts={"returned_ms": 2000}),
        Open(no=6, kind="tool", at=_at(2500)),
        done(7, "text", output="I do", at=_at(2600), duration_ms=50, agent=4, parent=4),
        done(8, "process", at=_at(0), duration_ms=90_000),
    ]
    retried = [done(1, "text", output="Done", at=_at(60_000), duration_ms=500)]
    without_times = [done(1, "text", output="Done")]
    [job], _ = await conversation(ledger_db, ledger_store, [first, without_times, retried])
    noon = int(BASE.timestamp() * 1000)
    assert await ledger_store.conversation_contexts.times(job, user_id=OWNER) == [
        AttemptTiming(
            started=noon,
            ended=noon + 7000,
            tools=[(noon + 1000, noon + 4000)],
            tool_calls=3,
            untimed_tool_calls=1,
            written={"reasoning": (400, 1), "text": (300, 1), "toolarg": (100, 1)},
        ),
        AttemptTiming(
            started=noon + 60_000,
            ended=noon + 60_500,
            tools=[],
            tool_calls=0,
            untimed_tool_calls=0,
            written={"reasoning": (0, 0), "text": (500, 1), "toolarg": (0, 0)},
        ),
    ]


async def test_the_start_of_the_sandbox_is_not_in_the_time_of_an_attempt(
    ledger_db, ledger_store
) -> None:
    failed = [done(1, "event", name="started", at=_at(0)), done(2, "event", at=_at(9000))]
    ran = [
        done(1, "event", name="started", at=_at(10_000)),
        done(2, "event", name="environment_prepared", at=_at(15_000)),
        done(3, "event", name="turn_started", at=_at(30_000)),
        done(4, "text", output="Done", at=_at(32_000), duration_ms=1000),
        done(5, "event", name="result", at=_at(33_500)),
        done(6, "event", name="shared_workspace_settled", at=_at(35_000)),
    ]
    [job], _ = await conversation(ledger_db, ledger_store, [failed, ran])
    noon = int(BASE.timestamp() * 1000)
    # The attempt that no prompt reached has no time of its agent.
    [timing] = await ledger_store.conversation_contexts.times(job, user_id=OWNER)
    assert (timing.started, timing.ended) == (noon + 30_000, noon + 33_500)


async def test_what_changed_the_context_is_listed_with_what_its_record_says(
    ledger_db, ledger_store
) -> None:
    told = {"pre_tokens": 900, "post_tokens": 200, "trigger": "auto"}
    memory = {"items": 2, "names": ["style", "tests"]}
    records = [
        done(1, "event", name="platform_memory", facts={"output_chars": 40}, data=memory),
        done(2, "event", name="init", data={"harness": {"permission_mode": "default"}}),
        asked(3, 900),
        done(4, "event", name="context_injection", output="x" * 8, data={"source": "hook"}),
        Open(no=5, kind="tool", name="Task"),
        done(6, "event", name="context_injection", output="Its own", agent=5, parent=5),
        # What the start says and what the end says are of one compaction.
        Open(no=7, kind="event", name="compaction_start", data={"compaction": {"trigger": "x"}}),
        End(no=7, data={"compaction": told}),
        asked(8, 210),
        done(9, "tool", name="EnterPlanMode"),
        done(10, "event", name="context_prune", data={"tool": "Read", "chars": 70}),
    ]
    later = [done(1, "event", name="init", data={"harness": {"permission_mode": "plan"}})]
    [job, _], [attempt, _] = await conversation(ledger_db, ledger_store, [records], [later])
    view = await view_of(ledger_store, job)
    said = [
        event.model_dump(exclude_defaults=True, exclude={"job_id", "turn_no", "kind", "source"})
        for event in view.events
    ]
    assert [(event.kind, event.source) for event in view.events] == [
        ("injection", "platform_memory"),
        ("injection", "hook"),
        ("compaction", "cli_compact_boundary"),
        ("mode", "claude_plan_tool"),
        ("prune", "cli"),
        ("mode", "claude_init"),
    ]
    memory, hook, compaction, planned, pruned, mode = said
    assert (memory["items"], memory["names"], memory["chars"]) == (2, ["style", "tests"], 40)
    assert (memory["span_id"], memory["next_request"]) == (f"{attempt}:1", 0)
    assert (hook["tokens"], hook["next_request"]) == (2, 1)
    assert compaction == {
        "label": "auto",
        "before_tokens": 900,
        "after_tokens": 200,
        "tokens": -700,
        "observed_before": 900,
        "observed_after": 210,
        "span_id": f"{attempt}:7",
        "next_request": 1,
    }
    assert planned["to_value"] == "plan_entered"
    assert (pruned["label"], pruned["chars"]) == ("Read", 70)
    assert (mode["from_value"], mode["to_value"]) == ("default", "plan")


async def test_of_too_many_changes_the_newest_are_read(
    ledger_db, ledger_store, monkeypatch
) -> None:
    told = [done(no, "event", name="platform_memory", facts={"output_chars": 9}) for no in (1, 2)]
    [job, _], attempts = await conversation(ledger_db, ledger_store, [told], [told])
    monkeypatch.setattr(conversation_contexts, "_MOST_MARKS", 3)
    events = (await view_of(ledger_store, job)).events
    first, second = attempts
    assert [event.span_id for event in events] == [f"{first}:2", f"{second}:1", f"{second}:2"]


def _measured(no: int, system: int) -> Open:
    size = {"chars": system, "ascii": system, "cjk": 0}
    prefix = {"fp": f"p{system}", "system": size | {"parts": 1}, "tools": size | {"count": 1}}
    return done(no, "event", name="request_prefix", data={"prefix": prefix})


async def test_the_measured_prefix_is_of_the_newest_turn_that_has_one(
    ledger_db, ledger_store
) -> None:
    turns = [[[_measured(1, 400)]], [[_measured(1, 4000)], [_measured(1, 800)]], [[asked(1)]]]
    [job, *_], _ = await conversation(ledger_db, ledger_store, *turns)
    shares = {share.key: share for share in (await view_of(ledger_store, job)).recorded.shares}
    assert (shares["system_prompt"].tokens, shares["tool_schemas"].items) == (200, 1)


async def test_what_a_sandbox_made_up_costs_a_conversation_nothing(ledger_db, ledger_store) -> None:
    """Its sizes can be beyond any text, and its report anything at all."""
    made_up = {"output_chars": 2**52, "output_estimate": 2**52}
    records = [
        _measured(1, 400),
        done(2, "event", name="request_prefix", data={"prefix": "anything"}),
        done(3, "event", name="platform_memory", facts=made_up),
        asked(4, 100),
    ]
    [job], _ = await conversation(ledger_db, ledger_store, [records])
    view = await view_of(ledger_store, job)
    assert [point.prompt_tokens for point in view.requests] == [100]
    assert {share.key: share.tokens for share in view.recorded.shares}["system_prompt"] == 100


async def test_an_opened_request_names_what_it_left_out(ledger_db, ledger_store) -> None:
    first = [
        done(1, "text", output="Before"),
        done(2, "event", name="platform_memory", facts={"output_chars": 9}),
        done(3, "event", name="compact_boundary"),
        done(4, "event", name="compaction_summary", output="So far"),
    ]
    cut = [done(1, "text", output="Cut"), done(2, "thinking", output="Hm")]
    asking = [
        done(1, "tool", name="Task", input="Look into it"),
        done(2, "text", output="I do", agent=1, parent=1),
        done(3, "tool", input="a", output="b", agent=1, parent=1),
        asked(4, 100),
        done(5, "text", output="Its own answer", parent=4),
        done(6, "tool", name="Bash", input="ls", output="a.txt", parent=4),
        done(7, "text", output="And the next one", parent=0),
        done(8, "text", output="I did", agent=1, parent=1),
    ]
    jobs, attempts = await conversation(ledger_db, ledger_store, [first], [cut, asking])
    read = await ledger_store.conversation_contexts.request(
        jobs[0], user_id=OWNER, answer=(attempts[-1], 4), previews=1
    )
    opened = assemble_request(read).reconstructed
    assert opened.excluded == {
        # The first turn's prompt and its text. What the platform added is no recorded text.
        "compacted": 2,
        "superseded_attempts": 2,
        "subagent": 3,
        "this_request_output": 2,
    }
    assert opened.boundary.turn_no == 1
    # Of the texts only the largest is shown, and every prompt.
    shown = {(entry.category, entry.turn_no): entry.preview for entry in opened.entries}
    assert shown == {
        ("summary", 1): "",
        ("user", 2): "Prompt 2",
        ("tool_calls", 2): "Look into it",
    }


@pytest.mark.parametrize(
    ("earlier", "peak"),
    [
        # The first of two that are equally large, with what it added to the one before it.
        ([[100, 900], [900, 200]], (0, 2, 800)),
        ([[100, 500], [900, 200]], (1, 1, 400)),
        ([[100, 200], [500, 350]], (1, 1, 300)),
        ([[400, 100], [200, 350]], (0, 1, None)),
    ],
)
async def test_a_view_of_the_newest_requests_counts_all_and_knows_the_largest(
    ledger_db, ledger_store, monkeypatch, earlier, peak
) -> None:
    sizes = [*earlier, [300, 400]]
    turns = [[[asked(no, size) for no, size in enumerate(turn, 1)]] for turn in sizes]
    [job, *_], attempts = await conversation(ledger_db, ledger_store, *turns)
    monkeypatch.setattr(context_view, "MAX_VIEW_POINTS", 2)
    read = await ledger_store.conversation_contexts.overview(job, user_id=OWNER, newest=2)
    view = context_view.assemble_thread_context(read, generated_at=BASE)
    assert [(point.index, point.prompt_tokens, point.delta_tokens) for point in view.requests] == [
        (4, 300, 300 - earlier[1][1]),
        (5, 400, 100),
    ]
    assert view.main_requests == 6
    place, no, added = peak
    assert (view.peak.span_id, view.peak.delta_tokens) == (f"{attempts[place]}:{no}", added)


async def test_a_context_with_too_many_texts_lacks_the_oldest_and_says_so(
    ledger_db, ledger_store, monkeypatch
) -> None:
    turns = [[[done(no, "text", output=f"{turn}.{no}") for no in (1, 2, 3)]] for turn in (1, 2)]
    turns[1][0].append(asked(4, 100))
    [job, _], [_, attempt] = await conversation(ledger_db, ledger_store, *turns)
    contexts = ledger_store.conversation_contexts
    for most, capped in ((6, False), (4, True)):
        monkeypatch.setattr(conversation_contexts, "_MOST_TEXTS", most)
        bands = window_bands(await contexts.carried(job, user_id=OWNER, first=0, last=0))
        assert bands.texts_capped is capped
        [request] = bands.requests
        numbers = [key.split(":")[1] for key, category, _ in request.items if category != "user"]
        assert numbers == ["1", "2", "3", "1", "2", "3"][-most:]
        read = await contexts.request(job, user_id=OWNER, answer=(attempt, 4), previews=0)
        assert assemble_request(read).reconstructed.capped is capped


async def test_a_text_is_read_by_characters(ledger_db, ledger_store) -> None:
    written = "a🚀修é\n"
    records = [
        done(1, "text", output=written, facts={"output_truncated": True}),
        done(2, "tool", name="Bash", input={"command": "ls"}, facts={"input_truncated": True}),
        Open(no=3, kind="thinking"),
        Grow(no=3, text="A first try"),
        Grow(no=3, text="An", reset=True),
        Grow(no=3, text="other"),
    ]
    [job], [attempt] = await conversation(ledger_db, ledger_store, [records])

    async def part(no: int, side: str, offset: int = 0, limit: int = 100) -> tuple[Any, ...]:
        found = await ledger_store.conversation_contexts.text(
            job, user_id=OWNER, span=(attempt, no), side=side, offset=offset, limit=limit
        )
        return found.text, found.chars, found.cut

    assert await part(1, "output") == (written, 5, True)
    assert await part(1, "output", 1, 2) == ("🚀修", 5, True)
    assert await part(1, "output", 5) == ("", 5, True)
    assert await part(2, "input") == ('{"command": "ls"}', 17, True)
    # It returned nothing, and nothing says that this was cut.
    assert await part(2, "output") == ("", 0, False)
    assert await part(3, "output") == ("Another", 7, False)


async def test_only_its_owner_reads_a_conversation_and_only_until_it_is_deleted(
    ledger_db, ledger_store
) -> None:
    records = [done(1, "text", output="Mine"), asked(2, 100)]
    [job], [attempt] = await conversation(ledger_db, ledger_store, [records])
    [other], [others] = await conversation(
        ledger_db, ledger_store, [records], thread_id="athr_second"
    )
    contexts = ledger_store.conversation_contexts

    async def reads(job_id: str, attempt_id: int, user_id: str = OWNER) -> list[bool]:
        return [
            found is not None
            for found in (
                await contexts.overview(job_id, user_id=user_id, newest=9),
                await contexts.times(job_id, user_id=user_id),
                await contexts.carried(job_id, user_id=user_id, first=0, last=0),
                await contexts.request(job_id, user_id=user_id, answer=(attempt_id, 2), previews=1),
                await contexts.text(
                    job_id, user_id=user_id, span=(attempt_id, 1), side="output", offset=0, limit=9
                ),
            )
        ]

    assert await reads(job, attempt) == [True] * 5
    assert await reads(job, attempt, OTHER) == [False] * 5
    # A request and a text of another conversation are not in this one, though both are the owner's.
    assert await reads(job, others) == [True, True, True, False, False]
    await ledger_db.execute(
        "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1", "athr_second"
    )
    assert await reads(other, others) == [False] * 5


@pytest.mark.parametrize("path", RECORDED, ids=lambda path: path.stem)
async def test_the_pages_agree_on_a_recorded_turn(ledger_db, ledger_store, path) -> None:
    """Each adds the texts of a request up in its own way."""
    told = json.loads(path.read_text())
    await add_thread(ledger_db, ledger_store, "athr_recorded")
    job = await add_turn(ledger_db, ledger_store, "athr_recorded", runtime=told["runtime"])
    await add_attempt(ledger_db, job)
    await events(ledger_db, job, [(each["event_type"], each["payload"]) for each in told["events"]])
    await read_events(ledger_store)
    contexts = ledger_store.conversation_contexts
    view = await view_of(ledger_store, job)
    answers = [
        span
        for span in told["spans"]
        if span["kind"] == "answer" and "agent" not in span
        if "prompt_tokens" in span.get("facts", {}) or span.get("state") == "done"
    ]
    assert [point.prompt_tokens for point in view.requests] == [
        answer.get("facts", {}).get("prompt_tokens") for answer in answers
    ]
    if not answers:
        return
    read = await contexts.carried(job, user_id=OWNER, first=0, last=len(answers) - 1)
    for point, band in zip(view.requests, window_bands(read).requests, strict=True):
        attempt, no = map(int, point.span_id.split(":"))
        opened = assemble_request(
            await contexts.request(job, user_id=OWNER, answer=(attempt, no), previews=300)
        )
        carried = {each.key: each.tokens for each in opened.reconstructed.categories}
        for part in opened.platform:
            carried[part.key] = carried.get(part.key, 0) + part.tokens
        by_category = dict(zip(view.category_keys, point.categories, strict=True))
        assert carried == {key: tokens for key, tokens in by_category.items() if tokens}
        assert sum(tokens for _, _, tokens in band.items) == sum(point.categories)
        for entry in opened.reconstructed.entries:
            if entry.span_id is None:
                continue
            attempt, no = map(int, entry.span_id.split(":"))
            text = await contexts.text(
                job, user_id=OWNER, span=(attempt, no), side=entry.side, offset=0, limit=10**6
            )
            called = entry.name if entry.category == "tool_calls" else ""
            assert (entry.chars, entry.tokens) == size_of(f"{called}{text.text}")
