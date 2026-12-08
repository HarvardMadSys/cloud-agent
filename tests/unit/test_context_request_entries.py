"""A composition builds a model only for the entries it lists, and answers as before.

A request's composition walks every stored item its turns carried: the
category totals, the excluded counts and the entry total cover them all. It
lists only the ``MAX_REQUEST_ENTRIES`` items with the most tokens, so a model
is built only for those. The seeded conversation of
:mod:`tests.unit.test_context_dna_window` is read as the composition read
reads it, its rows given the tool ids, previews and clipping marks
``_REQUEST_EVENTS_SQL`` also projects; each request must compose to the JSON
recorded before the walk stopped building a model per item
(``tests/fixtures/context_request_compositions.json``, written by
:func:`record`), with ``MAX_REQUEST_ENTRIES`` lowered to ``LISTED`` so the
fixture stays small and the cut falls where ties can be got wrong.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tests.unit.test_context_dna_window import CAPPED_READ, _conversation

from cloud_agent.context import context_request
from cloud_agent.context.context_request import (
    CompositionEntry,
    RequestComposition,
    assemble_request,
    locate_request,
)
from cloud_agent.context.context_view import request_points
from cloud_agent.storage.repositories.context_queries import MAX_REQUEST_EVENTS

if TYPE_CHECKING:
    import pytest

    from cloud_agent.context.context_request import LocatedRequest

REPO_ROOT = Path(__file__).resolve().parents[2]
RECORDED = REPO_ROOT / "tests/fixtures/context_request_compositions.json"
#: Entries a composition lists in the recorded cases (``MAX_REQUEST_ENTRIES`` there).
LISTED = 11
#: A tool name longer than a label keeps.
_LONG_NAME = "mcp__docs__" + "search_every_page_" * 14
#: Previews as stored: whitespace runs, longer than a preview keeps, none.
_PREVIEWS = (
    None,
    "",
    "ls -la\n\ttotal 48\n",
    "  leading,   inner\t\tand trailing  ",
    "思考 code  中文\n结果",
    "word " * 60,
    "x" * 250,
)

#: Each case: the request's view index, and how many rows its read returns.
REQUESTS: dict[str, tuple[int, int]] = {
    # The first request carries its prompt alone.
    "prompt only": (0, MAX_REQUEST_EVENTS),
    # Thirteen carried, four of them tool calls without text: the cut falls
    # inside that run of zero-token entries.
    "zero-token cut": (4, MAX_REQUEST_EVENTS),
    # After the kept attempt's compaction, beside a superseded attempt and a
    # delegated agent's answer.
    "after a compaction": (10, MAX_REQUEST_EVENTS),
    # Codex, whose answers before each report are that request's own.
    "reports after answers": (14, MAX_REQUEST_EVENTS),
    # The last request: hundreds carried, and the cut falls between two
    # entries of equal tokens.
    "last": (164, MAX_REQUEST_EVENTS),
    # The same request, its read stopped early as a capped read stops.
    "capped": (164, CAPPED_READ),
}


def _projected(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows with what a composition reads beyond DNA: tool ids, previews, clipping."""
    rng = random.Random(1348)
    calls: dict[int, str] = {}
    projected = []
    for row in rows:
        extra: dict[str, Any] = {
            "preview": rng.choice(_PREVIEWS),
            "truncated": rng.random() < 0.15,
            "stored_chars": None,
        }
        if row["event_type"] == "tool_use":
            extra["call_id"] = calls[row["attempt_id"]] = f"call_{row['id']}"
            if rng.random() < 0.2:
                extra["name"] = _LONG_NAME
        elif row["event_type"] == "tool_result":
            extra["tool_use_id"] = calls.pop(row["attempt_id"], None)
        elif row["phase"] == "compaction_summary":
            # The stored summary is a clipped copy of a longer one.
            extra["stored_chars"] = row["chars"] + 500
        projected.append({**row, **extra})
    return projected


#: One request as ``request_composition`` reads it: located, its usage id, the
#: carried rows newest first, the carried turns' prompts, the superseded
#: attempts' totals, and whether the read stopped at its bound.
_Case = tuple[
    "LocatedRequest", str | None, list[dict[str, Any]], list[dict[str, Any]], dict[str, int], bool
]


def _cases() -> dict[str, _Case]:
    """Each request in ``REQUESTS`` as ``request_composition`` reads it."""
    jobs, attempts = _conversation()
    stored = [attempt.stored() for attempt in attempts]
    points = request_points(jobs=jobs, attempts=stored)
    content = [row for attempt in attempts for row in _projected(attempt.rows())]
    usage = {row["id"]: row["usage_id"] for row in content}
    content.sort(key=lambda row: -row["id"])
    prompts = [
        {
            "job_id": job["job_id"],
            "turn_no": job["turn_no"],
            "chars": 40 * job["turn_no"] + 3,
            "ascii": 40 * job["turn_no"],
            "cjk": 3,
            "preview": f"  修复 turn {job['turn_no']}\n\tplease  ",
        }
        for job in jobs
    ]
    cases: dict[str, _Case] = {}
    for name, (index, limit) in REQUESTS.items():
        [point] = points.listed(index, index)
        located = locate_request(point=point, jobs=jobs, attempts=stored)
        rows = [
            row
            for row in content
            if row["attempt_id"] in located.carried_attempts
            and (row["attempt_id"] != point.attempt_id or row["seq"] < point.seq)
        ][:limit]
        superseded = [r for r in content if r["attempt_id"] in located.superseded_attempts]
        cases[name] = (
            located,
            usage.get(point.event_id),
            rows,
            [p for p in prompts if p["job_id"] in located.carried_jobs],
            {"entries": len(superseded), "chars": sum(r["chars"] for r in superseded)},
            len(rows) >= limit,
        )
    return cases


def _compose(case: _Case) -> RequestComposition:
    located, usage_id, rows, prompts, superseded, capped = case
    return assemble_request(
        thread_id="th",
        located=located,
        usage_id=usage_id,
        prompts=prompts,
        events=rows,
        superseded=superseded,
        snapshot=None,
        events_capped=capped,
    )


def _lines(composition: RequestComposition) -> str:
    """A composition as JSON, a line per listed entry."""
    fields = json.loads(composition.model_dump_json())
    rebuilt = fields.pop("reconstructed")
    entries = ",\n".join(
        f"   {json.dumps(entry, ensure_ascii=False)}" for entry in rebuilt.pop("entries")
    )
    head = json.dumps(fields, ensure_ascii=False)[1:-1]
    rest = json.dumps(rebuilt, ensure_ascii=False)[1:-1]
    return f'{{{head}, "reconstructed": {{{rest}, "entries": [\n{entries}\n  ]}}}}'


def record() -> None:
    """Write each case's composition to the fixture, a line per listed entry.

    ``uv run python -c "from tests.unit.test_context_request_entries import record; record()"``
    """
    limit, context_request.MAX_REQUEST_ENTRIES = context_request.MAX_REQUEST_ENTRIES, LISTED
    try:
        lines = [
            f" {json.dumps(name)}: {_lines(_compose(case))}" for name, case in _cases().items()
        ]
    finally:
        context_request.MAX_REQUEST_ENTRIES = limit
    RECORDED.write_text("{\n" + ",\n".join(lines) + "\n}\n")


def test_each_request_composes_to_the_json_recorded_before_entries_were_built_lazily(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(context_request, "MAX_REQUEST_ENTRIES", LISTED)
    recorded = json.loads(RECORDED.read_text())
    for name, case in _cases().items():
        assert json.loads(_compose(case).model_dump_json()) == recorded[name], (
            f"request {name!r} no longer matches {RECORDED.relative_to(REPO_ROOT)}. If the "
            "change is intended, run record() and say in the pull request what moved."
        )


def test_the_cases_keep_what_listing_lazily_could_get_wrong(monkeypatch: pytest.MonkeyPatch):
    cases = _cases()
    monkeypatch.setattr(context_request, "MAX_REQUEST_ENTRIES", LISTED + 3)
    wider = {name: _compose(case).reconstructed for name, case in cases.items()}
    monkeypatch.setattr(context_request, "MAX_REQUEST_ENTRIES", LISTED)
    rebuilt = {name: _compose(case).reconstructed for name, case in cases.items()}
    for name in ("zero-token cut", "last"):
        listed, more = rebuilt[name].entries, wider[name].entries
        # The cut falls between equal tokens: the earlier entry is listed.
        assert listed == more[:LISTED] and listed[-1].tokens == more[LISTED].tokens
        last_in, first_out = listed[-1].event_id, more[LISTED].event_id
        assert last_in is not None and first_out is not None and last_in < first_out
    assert rebuilt["zero-token cut"].entries[-1].tokens == 0
    every = [entry for composition in rebuilt.values() for entry in composition.entries]
    # A listed entry's label and preview are clipped, its preview's whitespace folded.
    assert any(entry.label == _LONG_NAME[:200] for entry in every)
    assert any(len(entry.preview) == 200 for entry in every)
    assert any(entry.preview == "ls -la total 48" for entry in every)
    # A summary whose stored copy is clipped is listed as truncated.
    compaction = rebuilt["after a compaction"].entries
    assert next(e for e in compaction if e.category == "compaction_summary").truncated
    excluded = {key for c in rebuilt.values() for key, tally in c.excluded.items() if tally.entries}
    assert excluded == {"compacted", "superseded_attempts", "subagent", "this_request_output"}
    assert rebuilt["capped"].events_capped and not rebuilt["last"].events_capped


class _Counted(CompositionEntry):
    """A ``CompositionEntry`` that counts the models built, by any constructor."""

    built: ClassVar[int] = 0

    def model_post_init(self, context: Any, /) -> None:
        type(self).built += 1


def test_a_composition_builds_a_model_only_for_each_entry_it_lists(
    monkeypatch: pytest.MonkeyPatch,
):
    """A regression to one model per carried item fails here, whatever the scale."""
    monkeypatch.setattr(context_request, "CompositionEntry", _Counted)
    monkeypatch.setattr(_Counted, "built", 0)
    rebuilt = _compose(_cases()["last"]).reconstructed

    assert rebuilt.entries_total > context_request.MAX_REQUEST_ENTRIES
    assert _Counted.built == len(rebuilt.entries) == context_request.MAX_REQUEST_ENTRIES
