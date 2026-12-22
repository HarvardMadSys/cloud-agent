"""DNA bands: the items each request carried, in order, keyed by identity.

Adapted from bowenliang123/dsh-context ``src/client/dna.ts`` (Apache-2.0, commit
32982aa6aa2c70fbda6b81281de98a72ea625001). The items are the stored content
:func:`cloud_agent.context.context_request.walk_composition` assigns to a request. A window of
requests is read at once: each attempt's rows are sized and put in sequence order once, with running
totals, so a request's items come from one run of each carried attempt instead of from visiting
every row again.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.context.context_request import RequestScope, event_category, row_reason, row_tokens

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.context.context_request import LocatedRequest

MAX_DNA_REQUESTS = 60
#: Items one request's bands list; past it, the earliest are folded into one.
MAX_DNA_ITEMS = 200


class DnaRequest(BaseModel):
    """One request's items, in transcript order: ``[key, category, tokens]``."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    event_id: int
    items: list[tuple[str, str, int]]
    #: Tokens of the earliest items, folded together past ``MAX_DNA_ITEMS``.
    folded_tokens: int = Field(default=0, ge=0)


class DnaBands(BaseModel):
    """DNA bands for a window of requests; recorded estimates throughout."""

    model_config = ConfigDict(extra="forbid")

    requests: list[DnaRequest]
    #: The bounded event read stopped early: earlier items may be missing.
    events_capped: bool = False


Item = tuple[str, str, int]


@dataclass
class _Attempt:
    """One attempt's content rows in the window, in sequence order."""

    seqs: list[int] = field(default_factory=list)
    rows: list[Mapping[str, Any]] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    #: ``totals[i]`` is the tokens of ``items[:i]``.
    totals: list[int] = field(default_factory=lambda: [0])
    by_usage: dict[Any, list[int]] = field(default_factory=dict)

    def first_carried(self, turn: tuple[int, int], boundary: tuple[int, int, int]) -> int:
        """The first position whose ``(turn_no, attempt_rank, seq)`` is not before ``boundary``."""
        return bisect_left(self.seqs, boundary, key=lambda seq: (turn[0], turn[1], seq))

    def own_output(self, lo: int, hi: int, turn: tuple[int, int], scope: RequestScope) -> set[int]:
        """Positions ``lo``..``hi - 1`` that :func:`row_reason` says are the request's own output.

        Only a row with the request's usage id, or after the previous report when reports follow
        their responses, can be.
        """
        asked: set[int] = set()
        if scope.usage_id:
            asked.update(self.by_usage.get(scope.usage_id, ()))
        if scope.report_after_response:
            asked.update(range(max(lo, bisect_right(self.seqs, scope.previous_report_seq)), hi))
        return {
            position
            for position in asked
            if lo <= position < hi
            and row_reason(self.rows[position], (*turn, self.seqs[position]), scope) is not None
        }


@dataclass(frozen=True, slots=True)
class _Run:
    """What a request carries of one attempt: rows ``lo``..``hi - 1`` less ``excluded``."""

    attempt: _Attempt
    lo: int
    hi: int
    excluded: set[int]

    @property
    def count(self) -> int:
        return self.hi - self.lo - len(self.excluded)

    @property
    def tokens(self) -> int:
        totals, items = self.attempt.totals, self.attempt.items
        return totals[self.hi] - totals[self.lo] - sum(items[i][2] for i in self.excluded)

    def last(self, limit: int) -> list[Item]:
        items = self.attempt.items
        if not self.excluded:
            return items[max(self.lo, self.hi - limit) : self.hi]
        kept: list[Item] = []
        position = self.hi
        while position > self.lo and len(kept) < limit:
            position -= 1
            if position not in self.excluded:
                kept.append(items[position])
        kept.reverse()
        return kept


class PreparedRows:
    """The window's content rows, categorized and sized once, by attempt in sequence order."""

    def __init__(self, events: Sequence[Mapping[str, Any]]) -> None:
        by_attempt: dict[int, list[tuple[int, Mapping[str, Any], str]]] = {}
        for row in events:
            category = event_category(row)
            # A delegated agent's own content is no request's (row_reason).
            if category is not None and not row.get("subagent"):
                by_attempt.setdefault(int(row["attempt_id"]), []).append(
                    (int(row.get("seq") or 0), row, category)
                )
        self._attempts: dict[int, _Attempt] = {}
        for attempt_id, entries in by_attempt.items():
            attempt = self._attempts[attempt_id] = _Attempt()
            # Stable: rows of one sequence number keep the read's order.
            for position, (seq, row, category) in enumerate(sorted(entries, key=itemgetter(0))):
                tokens = row_tokens(row)
                attempt.seqs.append(seq)
                attempt.rows.append(row)
                attempt.items.append((f"e{row.get('id')}", category, tokens))
                attempt.totals.append(attempt.totals[-1] + tokens)
                attempt.by_usage.setdefault(row.get("usage_id"), []).append(position)

    def runs(self, carried: Mapping[int, tuple[str, int, int]], scope: RequestScope) -> list[_Run]:
        """What a request carries of each attempt, in transcript order.

        A request carries one attempt of each turn, so the attempts' rows never interleave.
        """
        runs: list[_Run] = []
        read = self._attempts.keys() & carried.keys()
        for turn, attempt_id in sorted(((carried[key][1], carried[key][2]), key) for key in read):
            attempt = self._attempts[attempt_id]
            lo, hi = 0, len(attempt.seqs)
            if scope.boundary_key is not None:
                # What came before the last compaction was compacted away.
                lo = attempt.first_carried(turn, scope.boundary_key)
            if attempt_id != scope.attempt_id:
                runs.append(_Run(attempt, lo, hi, set()))
                continue
            # Rows were read for the window's last request; this one stops at itself.
            hi = max(lo, bisect_right(attempt.seqs, scope.seq))
            runs.append(_Run(attempt, lo, hi, attempt.own_output(lo, hi, turn, scope)))
        return runs


def bands_for(
    located: LocatedRequest,
    *,
    prompts: Sequence[Mapping[str, Any]],
    rows: PreparedRows,
) -> DnaRequest:
    """One request's items, from rows prepared for a wider window.

    The same selection as :func:`walk_composition`.
    """
    point = located.point
    scope = RequestScope(
        attempt_id=point.attempt_id,
        seq=point.seq,
        usage_id=point.usage_id,
        previous_report_seq=located.previous_report_seq,
        report_after_response=located.report_after_response,
        boundary_key=located.boundary_key,
    )
    items: list[Item] = []
    jobs = set(located.carried_jobs)
    for turn in prompts:
        if str(turn["job_id"]) not in jobs:
            continue
        if scope.boundary_key is not None and (int(turn["turn_no"]), -1, 0) < scope.boundary_key:
            continue
        items.append((f"p{turn['job_id']}", "user_messages", row_tokens(turn)))
    runs = rows.runs(located.carried_attempts, scope)
    # The last MAX_DNA_ITEMS items, from the last run back, then the prompts.
    kept: list[Item] = []
    for run in reversed(runs):
        if len(kept) == MAX_DNA_ITEMS:
            break
        kept[:0] = run.last(MAX_DNA_ITEMS - len(kept))
    kept[:0] = items[max(0, len(items) - (MAX_DNA_ITEMS - len(kept))) :]
    tokens = sum(item[2] for item in items) + sum(run.tokens for run in runs)
    return DnaRequest(
        index=point.index,
        event_id=int(point.event_id or 0),
        items=kept,
        folded_tokens=tokens - sum(item[2] for item in kept),
    )


def window_bands(
    located: Sequence[LocatedRequest],
    *,
    prompts: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    events_capped: bool,
) -> DnaBands:
    """The bands of a window's requests, from its one read; CPU work the read runs on a thread."""
    rows = PreparedRows(events)
    return DnaBands(
        requests=[bands_for(item, prompts=prompts, rows=rows) for item in located],
        events_capped=events_capped,
    )
