"""Random conversations read by every page of the Context tab, beside a count of them by hand.

``tests.support.context_story`` writes what an agent does and, apart from it, what its requests
carried. Every page has to say the same.
"""

from __future__ import annotations

import random
from collections import Counter
from datetime import timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from tests.support.context_story import Request, Story, Text, Turn, requests_of
from tests.support.conversations import (
    BASE,
    OWNER,
    add_attempt,
    add_thread,
    add_turn,
    ranking,
    view_of,
)

from cloud_agent.context import context_dna
from cloud_agent.context.context_dna import window_bands
from cloud_agent.context.context_request import assemble_request
from cloud_agent.domain.carried_context import CATEGORIES, CONTEXT_TOTALS
from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent.storage._sql.trajectory_events import forget_records

if TYPE_CHECKING:
    from collections.abc import Iterable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]
THREAD = "athr_random"


class _Conversation(NamedTuple):
    turns: list[Turn]
    requests: list[Request]

    @property
    def job_id(self) -> str:
        return self.turns[-1].job_id

    @property
    def attempts(self) -> list[tuple[int, Story]]:
        return [attempt for turn in self.turns for attempt in turn.attempts]


@pytest.fixture(params=range(12))
async def conversation(request, ledger_db, ledger_store) -> _Conversation:
    """A random conversation, after some turns that a fork copied, whose last attempt may run on."""
    chance = random.Random(request.param)
    await add_thread(ledger_db, ledger_store, "athr_source")
    before = BASE - timedelta(days=30)
    source = await add_turn(ledger_db, ledger_store, "athr_source", created_at=before)
    await add_thread(ledger_db, ledger_store, THREAD)
    turns = []
    copied, count = chance.randrange(3), chance.randrange(1, 5)
    for turn_no in range(1, copied + count + 1):
        own = turn_no > copied
        at = BASE + timedelta(hours=turn_no)
        prompt = " ".join(chance.choices(["修复 the login", "naïve", "🚀" * 7, "x"], k=turn_no))
        job_id = await add_turn(
            ledger_db,
            ledger_store,
            THREAD,
            turn_no,
            task_prompt=prompt,
            created_at=at,
            fork_source_job_id=None if own else source,
        )
        attempts = []
        # A turn that nobody took up has none.
        for tries_left in reversed(range(chance.choice([0, 1, 1, 1, 2, 3]) if own else 0)):
            story = Story(chance, at, steps=chance.choice([0, 5, 15, 40]))
            runs = turn_no == copied + count and not tries_left and chance.random() < 0.3
            attempt_id = await add_attempt(ledger_db, job_id, at=at, over=not runs)
            await _upload(ledger_db, attempt_id, story, chance)
            attempts.append((attempt_id, story))
            at = story.last + timedelta(seconds=1)
        turns.append(Turn(job_id, prompt if own else None, attempts))
    return _Conversation(turns, requests_of(turns))


async def _upload(db, attempt_id: int, story: Story, chance: random.Random) -> None:
    """Store what an attempt recorded, as a host does: some records at a time."""
    left = list(story.records)
    while left:
        size = chance.choice([1, 2, 7, 50])
        async with db.acquire() as conn, conn.transaction():
            await append_records(conn, attempt_id, left[:size])
        del left[:size]


def _by_category(texts: Iterable[Text]) -> list[int]:
    tokens = Counter[str]()
    for text in texts:
        tokens[text.category] += text.size.tokens
    return [tokens[category] for category in CATEGORIES]


async def test_the_context_view_lists_every_request_with_what_it_carried(
    conversation, ledger_store
) -> None:
    requests = conversation.requests
    view = await view_of(ledger_store, conversation.job_id)
    sizes = [None, *(request.size for request in requests)]
    assert [
        (
            point.span_id,
            point.prompt_tokens,
            point.delta_tokens,
            point.step_ms,
            point.after_compaction,
            point.categories,
        )
        for point in view.requests
    ] == [
        (
            request.span_id,
            request.size,
            None if None in (before, request.size) else request.size - before,
            request.step_ms,
            request.after_compaction,
            _by_category(request.texts),
        )
        for request, before in zip(requests, sizes, strict=False)
    ]
    assert view.main_requests == len(requests)
    assert view.subagent_requests == sum(
        story.subagent_requests for _, story in conversation.attempts
    )
    known = [request for request in requests if request.size]
    latest, peak = (known or requests or [None])[-1], max(known, key=_size, default=None)
    assert (view.latest and view.latest.point.span_id) == (latest and latest.span_id)
    assert (view.peak and view.peak.span_id) == (peak and peak.span_id)


def _size(request: Request) -> int:
    return request.size or 0


async def test_the_bands_of_a_request_are_the_texts_it_carried_in_order(
    conversation, ledger_store, monkeypatch
) -> None:
    requests = conversation.requests
    for first in range(0, len(requests), 20):
        read = await ledger_store.conversation_contexts.carried(
            conversation.job_id, user_id=OWNER, first=first, last=first + 19
        )
        expected = [
            (
                request.span_id,
                [(text.key, text.category, text.size.tokens) for text in request.texts],
            )
            for request in requests[first : first + 20]
        ]
        bands = window_bands(read)
        assert [band.index for band in bands.requests] == [
            *range(first, min(first + 20, len(requests)))
        ]
        assert [(band.span_id, band.items) for band in bands.requests] == expected
        assert not any(band.folded_tokens for band in bands.requests)

        with monkeypatch.context() as few:
            few.setattr(context_dna, "MAX_DNA_ITEMS", 6)
            bands = window_bands(read)
        assert [(band.span_id, band.items) for band in bands.requests] == [
            (span_id, items[-6:]) for span_id, items in expected
        ]
        assert [band.folded_tokens for band in bands.requests] == [
            sum(tokens for _, _, tokens in items[:-6]) for _, items in expected
        ]


async def test_an_opened_request_lists_its_texts_and_what_it_left_out(
    conversation, ledger_store
) -> None:
    listed_as = {
        point.span_id: point
        for point in (await view_of(ledger_store, conversation.job_id)).requests
    }
    for request in random.Random(1).sample(
        conversation.requests, min(8, len(conversation.requests))
    ):
        attempt_id, no = map(int, request.span_id.split(":"))
        read = await ledger_store.conversation_contexts.request(
            conversation.job_id, user_id=OWNER, answer=(attempt_id, no), previews=300
        )
        opened = assemble_request(read)
        assert opened.request == listed_as[request.span_id]
        own = [text for text in request.texts if not text.platform]
        listed = sorted(opened.reconstructed.entries, key=lambda entry: entry.position)
        assert [
            (
                f"{entry.span_id}:{entry.side}" if entry.span_id else entry.job_id,
                entry.category,
                entry.name,
                (entry.chars, entry.tokens),
                entry.truncated,
                entry.preview,
            )
            for entry in listed
        ] == [
            (
                text.key,
                text.category,
                text.name,
                text.size,
                text.cut,
                " ".join(text.text[:200].split()),
            )
            for text in own
        ]
        tokens = [entry.tokens for entry in opened.reconstructed.entries]
        assert all(larger >= smaller for larger, smaller in pairwise(tokens))
        wrapped = _by_category(text for text in request.texts if text.platform)
        assert {part.key: part.tokens for part in opened.platform} == {
            category: size for category, size in zip(CATEGORIES, wrapped, strict=True) if size
        }
        excluded = opened.reconstructed.excluded
        assert excluded["compacted"] == request.compacted
        assert excluded["superseded_attempts"] == request.replaced


async def test_a_text_is_read_in_parts(conversation, ledger_store) -> None:
    chance = random.Random(2)
    held = {text.key: text for request in conversation.requests for text in request.texts}
    recorded = [key for key, text in held.items() if ":" in key and not text.platform]
    for key in chance.sample(recorded, min(12, len(recorded))):
        attempt_id, no, side = key.split(":")
        parts: list[Any] = []
        while not parts or sum(len(part.text) for part in parts) < parts[0].chars:
            assert not parts or parts[-1].text
            parts.append(
                await ledger_store.conversation_contexts.text(
                    conversation.job_id,
                    user_id=OWNER,
                    span=(int(attempt_id), int(no)),
                    side=side,
                    offset=sum(len(part.text) for part in parts),
                    limit=chance.choice([1, 9, 80]),
                )
            )
        assert "".join(part.text for part in parts) == held[key].text
        assert {(part.name, part.cut) for part in parts} == {(held[key].name, held[key].cut)}


async def test_the_usage_page_adds_up_to_the_context_view(conversation, ledger_store) -> None:
    view = await view_of(ledger_store, conversation.job_id)
    [ranked] = (await ranking(ledger_store)).conversations
    assert ranked.attempts == len(conversation.attempts)
    assert (ranked.main_requests, ranked.subagent_requests) == (
        view.main_requests,
        view.subagent_requests,
    )
    assert ranked.peak_prompt_tokens == (view.peak and view.peak.prompt_tokens)
    assert ranked.latest_prompt_tokens == (view.latest and view.latest.point.prompt_tokens)
    compactions = sum(event.kind == "compaction" for event in view.events)
    assert ranked.compactions == compactions

    # Of each turn, what its last attempt recorded, compacted or not.
    own = [turn for turn in conversation.turns if turn.prompt is not None]
    kept = [turn.attempts[-1][1] for turn in own if turn.attempts]
    texts = [text for story in kept for text in story.texts]
    prompts = [Text(turn.job_id, "user", turn.prompt) for turn in own]
    tokens = dict(zip(CATEGORIES, _by_category([*texts, *prompts]), strict=True))
    items = Counter(text.category for text in [*texts, *prompts])
    assert {share.key: (share.tokens, share.items) for share in view.recorded.shares} == {
        category: (tokens[category], items[category]) for category in CATEGORIES if items[category]
    }
    assert view.recorded.truncated is any(text.cut for text in texts)

    recorded = ranked.composition.recorded
    assert {share.key: share.tokens for share in recorded.categories} == {
        key: size
        for key, size in {
            "turn_prompts": sum(prompt.size.tokens for prompt in prompts),
            "platform_context": sum(text.size.tokens for text in texts if text.platform),
            "user_messages": tokens["user"] - sum(prompt.size.tokens for prompt in prompts),
            "injected": tokens["inject"] - _platform(texts, "inject"),
            "skills": tokens["skill"] - _platform(texts, "skill"),
            "compaction_summary": tokens["summary"],
            **{
                key: tokens[key] for key in ("assistant", "reasoning", "tool_calls", "tool_results")
            },
        }.items()
        if size
    }
    assert recorded.turns == len(own)
    assert recorded.turns_truncated == sum(any(text.cut for text in story.texts) for story in kept)


def _platform(texts: Iterable[Text], category: str) -> int:
    return sum(text.size.tokens for text in texts if text.platform and text.category == category)


async def test_no_figure_depends_on_whether_totals_are_kept(
    conversation, ledger_db, ledger_store
) -> None:
    async def read() -> tuple[Any, Any]:
        view = await view_of(ledger_store, conversation.job_id)
        return view.model_dump(exclude={"generated_at"}), await ranking(ledger_store)

    over = [attempt for attempt in conversation.attempts if attempt[1].records]
    kept = await ledger_db.fetchval("SELECT COUNT(*) FROM agent_attempt_totals")
    assert kept in (len(over), len(over) - 1)
    before = await read()
    # As the revision that added these columns leaves the totals of older attempts.
    unknown = ", ".join(f"{column} = NULL" for column in CONTEXT_TOTALS)
    for lacking in (
        f"UPDATE agent_attempt_totals SET {unknown}",
        "DELETE FROM agent_attempt_totals",
    ):
        await ledger_db.execute(lacking)
        assert await read() == before


async def test_a_host_may_upload_its_records_in_any_portions(conversation, ledger_db) -> None:
    for attempt_id, story in conversation.attempts:

        async def rows(attempt_id: int = attempt_id) -> list[list[Any]]:
            return [
                await ledger_db.fetch(
                    f"SELECT * FROM {table} WHERE attempt_id = $1 ORDER BY 2", attempt_id
                )
                for table in ("agent_spans", "agent_attempt_totals")
            ]

        in_portions = await rows()
        async with ledger_db.acquire() as conn, conn.transaction():
            await forget_records(conn, attempt_id)
            await append_records(conn, attempt_id, story.records)
        assert await rows() == in_portions
