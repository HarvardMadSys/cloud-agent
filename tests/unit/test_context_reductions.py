"""What the process keeps of running attempts' context profiles stays within its bytes."""

from __future__ import annotations

import pickle

from tests.support.context_cuts import rows_of

from cloud_agent.context.context_profile import ContextProfileAccumulator
from cloud_agent.storage._sql import context_reductions
from cloud_agent.storage._sql.context_reductions import ContextReduction, KeptReductions


def _reduction(attempt_id: int, requests: int) -> ContextReduction:
    reduction = ContextReduction(ContextProfileAccumulator(attempt_id=attempt_id, job_id="job"))
    usage = {"input_tokens": 10, "cache_read_input_tokens": 1_000, "output_tokens": 5}
    reduction.fold(
        rows_of(("message", {"usage": usage, "usage_id": f"m{n}"}) for n in range(requests))
    )
    return reduction


def _size(reduction: ContextReduction) -> int:
    alone = KeptReductions()
    alone.keep(reduction)
    return alone.size


def test_the_longest_unread_go_when_the_bytes_are_used_up():
    small, large = _size(_reduction(1, 10)), _size(_reduction(4, 60))
    assert 2 * small < large < 6 * small
    kept = KeptReductions(max_bytes=large + small)
    for attempt_id in (1, 2, 3):
        kept.keep(_reduction(attempt_id, 10))
    assert kept.load(1) is not None  # Read again, so 2 is the longest unread.
    kept.keep(_reduction(4, 60))
    assert [attempt_id for attempt_id in range(1, 5) if kept.load(attempt_id)] == [1, 4]
    assert kept.size <= large + small


def test_one_that_grew_past_the_bytes_is_not_kept_and_leaves_the_others():
    kept = KeptReductions(max_bytes=3 * _size(_reduction(1, 10)))
    kept.keep(_reduction(1, 10))
    kept.keep(_reduction(2, 10))
    size = kept.size
    kept.keep(_reduction(2, 500))
    assert kept.load(2) is None
    assert kept.load(1) is not None
    assert 0 < kept.size < size


def test_a_large_attempt_is_not_kept_nor_pickled_to_its_end(monkeypatch):
    large = _reduction(1, 6_000)
    whole = len(pickle.dumps(large, protocol=pickle.HIGHEST_PROTOCOL))
    limit = whole // 3
    written = []
    write = context_reductions._Limited.write

    def counted(self, data):
        size = write(self, data)
        written.append(size)
        return size

    monkeypatch.setattr(context_reductions._Limited, "write", counted)
    kept = KeptReductions(max_attempt_bytes=limit)
    kept.keep(_reduction(2, 10))
    written.clear()
    kept.keep(large)
    assert 0 < sum(written) <= limit
    assert kept.load(1) is None
    assert kept.load(2) is not None


def test_keeping_one_again_and_dropping_it_counts_its_bytes_once():
    kept = KeptReductions()
    for _ in range(3):
        kept.keep(_reduction(1, 10))
    assert kept.size == _size(_reduction(1, 10))
    kept.drop(1)
    kept.drop(1)
    assert kept.size == 0
    assert kept.load(1) is None
