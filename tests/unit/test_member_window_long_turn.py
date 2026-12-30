"""The final report of a turn whose journal is longer than one read, or unread at its end."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.supervisor_stand_ins import sample_and_checkpoint
from tests.unit.test_shared_session_supervisor import (
    _HELD_S,
    SandboxError,
    _in_thread,
)
from tests.unit.test_shared_session_supervisor_lifecycle import (
    _RotatingJournalManager,
    _windowed_supervisor,
)

from cloud_agent.schemas.resources import WorkerTurnResourcesRequest
from cloud_agent_host.observe import guest_observer, member_window_census
from cloud_agent_host.observe.guest_observer import GuestObserverCursor
from cloud_agent_host.observe.member_resources import (
    NS_PER_TICK,
    MemberWindowHandle,
    MemberWindowSampler,
)
from cloud_agent_host.observe.member_window_census import MemberWindow

if TYPE_CHECKING:
    from cloud_agent_host.observe.guest_observer import GuestObservation

SECOND = 1_000_000_000
UID = 11001
#: Of one-task censuses, about five to a read.
SMALL_READ_BYTES = 2_000


class _LongTurnManager(_RotatingJournalManager):
    """A guest whose reads and drains are bounded, and whose observer writes each census asked for.

    Census ``n`` is taken ``n`` seconds into the turn, when its resident has used ``n`` seconds more
    CPU than at its start and its memory is ``n`` pages above one.
    """

    def __init__(self) -> None:
        super().__init__()
        self.cursor: GuestObserverCursor | None = None
        self.drain_fails = False
        self.journal_gone = False
        self.drained = threading.Event()
        self.released = False
        self.reads_after_release = 0

    def begin_guest_observation(self, spec, *, user_uid, measurement_id=None):
        cursor = super().begin_guest_observation(
            spec, user_uid=user_uid, measurement_id=measurement_id
        )
        # A guest that booted a while ago, so its resident predates the turn.
        self.cursor = replace(cursor, guest_mono_ns=1_000 * SECOND)
        return self.cursor

    def member_window_request(self, spec, argv, *, timeout_s):
        if argv[1] == "sample":
            self.census(int(argv[4]))
        return super().member_window_request(spec, argv, timeout_s=timeout_s)

    def census(self, seq: int) -> None:
        """Journal one census of the running turn's window."""
        assert self.cursor is not None
        opened = self.cursor.guest_mono_ns
        task = {
            "tid": 7,
            "tgid": 7,
            "uid": self.cursor.uid,
            "starttime": opened // NS_PER_TICK - 1,
            "cpu_ns": (100 + seq) * SECOND,
            "counters": 1,
        }
        record = {
            "version": 2,
            "seq": seq + 1,
            "kind": "window_sample",
            "mono_ns": opened + seq * SECOND,
            "measurement_id": self.cursor.measurement_id,
            "uid": self.cursor.uid,
            "window": {
                "sample_seq": seq,
                "counters": 0x5F,
                "address_spaces": 1,
                "pss_bytes": 4096 * (seq + 1),
                "pss_failed": 0,
                "task_detail": [task],
            },
        }
        self.append_journal(json.dumps(record, separators=(",", ":")).encode() + b"\n")

    def member_window_journal_delta(self, spec, cursor):
        if self.released:
            self.reads_after_release += 1
        if self.journal_gone:
            raise SandboxError("member window journal read failed: observer journal changed")
        payload, _ = super().member_window_journal_delta(spec, cursor)
        payload = payload[: guest_observer.MAX_OBSERVATION_BYTES]
        return payload, cursor.offset + len(payload)

    def drained_observation(self, cursor: GuestObserverCursor | None) -> GuestObservation:
        assert cursor is not None
        self.drained.set()
        if self.drain_fails:
            return guest_observer.GuestObservation.unavailable("observer status did not advance")
        size = len(self.journal) - cursor.offset
        count = min(size, guest_observer.MAX_OBSERVATION_BYTES)
        return guest_observer.finish_observation(
            cursor=cursor,
            snapshot=guest_observer.GuestObserverSnapshot(
                status=guest_observer.GuestObserverStatus(91, 9, 10**6, 0, 0),
                journal_size=len(self.journal),
                guest_mono_ns=1,
            ),
            payload=bytes(self.journal[cursor.offset : cursor.offset + count]),
            truncated=size > count,
        )

    def finish_guest_observation(self, spec, cursor, **options):
        try:
            return super().finish_guest_observation(spec, cursor, **options)
        finally:
            self.released = True


class _LongTurn:
    """One running turn, driven a census at a time."""

    def __init__(self, manager: _LongTurnManager) -> None:
        self.manager = manager
        self.supervisor, self.lease = _windowed_supervisor(manager)
        self.turn = self.supervisor.start_turn(
            "athr_source", self.lease.token, prompt="work", model="glm-5.1", reasoning_effort=None
        )
        member = self.supervisor.state.groups["asbx_shared"].members["athr_source"]
        assert member.window is not None
        self.window = member.window
        # The opening census, which the guest takes as the window opens.
        manager.census(0)

    def run_to(self, seq: int) -> None:
        """Let the turn's censuses run up to number ``seq``, with no checkpoint."""
        for number in range(self.window.census_seq + 1, seq + 1):
            self.manager.census(number)
        self.window.census_seq = seq

    def checkpoint(self) -> dict[str, Any]:
        """Take one more census and the checkpoint after it."""
        self.window.next_census_mono = 0.0
        sample_and_checkpoint(self.supervisor)
        report = self.supervisor.take_reported_checkpoint("athr_source", self.turn)
        assert report is not None
        return report

    def complete(self) -> dict[str, Any]:
        """End the turn, and return its report as the control plane would accept it."""
        telemetry = self.supervisor.complete_turn("athr_source", self.lease.token, self.turn)
        report = telemetry.turn_resources
        assert report is not None
        WorkerTurnResourcesRequest.model_validate(report)
        return report


@pytest.fixture
def manager(monkeypatch: pytest.MonkeyPatch) -> _LongTurnManager:
    monkeypatch.setattr(guest_observer, "MAX_OBSERVATION_BYTES", SMALL_READ_BYTES)
    return _LongTurnManager()


@pytest.fixture
def turn(manager: _LongTurnManager) -> _LongTurn:
    return _LongTurn(manager)


def _assert_covers(report: dict[str, Any], seq: int) -> None:
    """The report holds every census of the turn up to number ``seq``, each once."""
    assert report["cpu"]["usec"] == seq * 1_000_000
    assert report["memory"]["valid_samples"] == seq + 1
    assert report["memory"]["peak_bytes"] == 4096 * (seq + 1)
    assert report["window"]["observed_through_ms"] == seq * 1_000


@pytest.mark.parametrize("checkpointed", [True, False])
def test_a_turn_longer_than_one_read_is_reported_whole(manager, turn, checkpointed):
    """The drain's slice stops at its bound; what follows is read before the journal may rotate."""
    turn.run_to(14)
    if checkpointed:
        for _ in range(4):
            turn.checkpoint()
    turn.run_to(40)
    assert len(manager.journal) > 4 * SMALL_READ_BYTES

    report = turn.complete()

    assert report["state"] == "final"
    _assert_covers(report, 41)
    assert (report["cpu"]["status"], report["memory"]["status"]) == ("available", "available")
    assert report["window"]["duration_ms"] == 41_000
    assert manager.reads_after_release == 0


def test_a_tail_read_whole_is_complete_however_long_its_last_read_took(manager, turn, monkeypatch):
    while len(manager.journal) <= SMALL_READ_BYTES:
        turn.run_to(turn.window.census_seq + 1)
    seq = turn.window.census_seq + 1
    monkeypatch.setattr(member_window_census, "JOURNAL_TAIL_BUDGET_S", 0.05)
    read = manager.member_window_journal_delta

    def slow(*args: Any) -> tuple[bytes, int]:
        time.sleep(0.1)
        return read(*args)

    monkeypatch.setattr(manager, "member_window_journal_delta", slow)

    report = turn.complete()

    assert report["state"] == "final"
    _assert_covers(report, seq)
    assert report["cpu"]["status"] == "available"


def test_a_long_turns_unreadable_tail_leaves_what_its_checkpoints_measured(manager, turn):
    turn.run_to(14)
    for _ in range(4):
        last = turn.checkpoint()
    turn.window.handle = _opened_seconds_ago(turn.window.handle, 60)
    manager.journal_gone = True

    report = turn.complete()

    assert last["cpu"]["usec"] > 0
    assert report["report_seq"] > last["report_seq"]
    assert report["state"] == "collecting"
    assert report["cpu"]["usec"] == last["cpu"]["usec"]
    assert report["memory"]["peak_bytes"] == last["memory"]["peak_bytes"]
    assert report["cpu"]["reason_codes"] == ["window_prefix_retained"]


def test_a_long_turns_drained_slice_counts_when_nothing_else_was_read(manager, turn):
    turn.run_to(30)
    turn.window.handle = _opened_seconds_ago(turn.window.handle, 60)
    manager.journal_gone = True

    report = turn.complete()

    whole_lines = bytes(manager.journal[:SMALL_READ_BYTES]).count(b"\n")
    assert whole_lines > 1
    assert report["state"] == "collecting"
    _assert_covers(report, whole_lines - 1)


def test_a_failed_drain_does_not_replace_the_checkpoints_with_nothing(manager, turn):
    """The journal is still readable: only the count of dropped events is not known."""
    turn.run_to(2)
    turn.checkpoint()
    turn.run_to(5)
    manager.drain_fails = True

    report = turn.complete()

    assert report["state"] == "final"
    _assert_covers(report, 6)
    assert report["cpu"]["reason_codes"] == ["observer_unavailable"]
    assert report["cpu"]["status"] == "partial"


def test_a_failed_drain_of_a_lost_journal_keeps_the_last_checkpoint(manager, turn):
    """As when the observer restarted mid-turn."""
    turn.run_to(2)
    last = turn.checkpoint()
    turn.window.handle = _opened_seconds_ago(turn.window.handle, 60)
    manager.drain_fails = manager.journal_gone = True

    report = turn.complete()

    assert report["state"] == "collecting"
    assert report["cpu"]["usec"] == last["cpu"]["usec"] == 3_000_000
    assert report["memory"]["peak_bytes"] == last["memory"]["peak_bytes"]
    assert "window_prefix_retained" in report["cpu"]["reason_codes"]


@pytest.fixture
def folded(turn: _LongTurn, monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Every slice handed to the running turn's accumulator, in order."""
    slices: list[bytes] = []
    consume = turn.window.accumulator.consume

    def recorded(payload: bytes, **options: Any) -> int:
        slices.append(payload)
        return consume(payload, **options)

    monkeypatch.setattr(turn.window.accumulator, "consume", recorded)
    return slices


@pytest.mark.parametrize("checkpoints", [0, 4])
def test_a_long_turn_ends_without_a_checkpoint_whose_read_is_held(
    manager, turn, folded, monkeypatch, checkpoints
):
    """The drained slice counts even if no checkpoint was ever read, and no byte counts twice."""
    held, release = threading.Event(), threading.Event()
    read = manager.member_window_journal_delta

    def held_read(spec, cursor):
        slice_and_end = read(spec, cursor)
        if not held.is_set():
            held.set()
            assert release.wait(timeout=_HELD_S)
        return slice_and_end

    monkeypatch.setattr(member_window_census, "JOURNAL_TAIL_BUDGET_S", 0.5)
    for _ in range(checkpoints):
        turn.checkpoint()
    turn.run_to(30)
    monkeypatch.setattr(manager, "member_window_journal_delta", held_read)
    turn.window.next_census_mono = 0.0
    turn.supervisor.sample_open_windows()
    try:
        assert held.wait(timeout=_HELD_S)
        report = turn.complete()
    finally:
        release.set()
        turn.supervisor._windows.quiesce()

    assert report["state"] == "final"
    _assert_covers(report, 32)
    assert report["cpu"]["status"] == "available"
    # The held read has ended by now too.
    assert b"".join(folded) == bytes(manager.journal)


def test_a_long_turns_end_waits_for_a_checkpoint_that_is_folding(
    manager, turn, folded, monkeypatch
):
    held, release = threading.Event(), threading.Event()
    consume = turn.window.accumulator.consume

    def held_fold(payload, **options):
        if not held.is_set():
            held.set()
            assert release.wait(timeout=_HELD_S)
        return consume(payload, **options)

    monkeypatch.setattr(turn.window.accumulator, "consume", held_fold)
    turn.run_to(30)
    turn.window.next_census_mono = 0.0
    turn.supervisor.sample_open_windows()
    try:
        assert held.wait(timeout=_HELD_S)
        ending, outcome = _in_thread(turn.complete)
        assert manager.drained.wait(timeout=_HELD_S)
        # Time enough to end the turn, were nothing holding it.
        ending.join(timeout=0.5)
        assert ending.is_alive()
        assert folded == []
    finally:
        release.set()
        turn.supervisor._windows.quiesce()
    ending.join(timeout=_HELD_S)
    assert "error" not in outcome

    assert outcome["value"]["state"] == "final"
    _assert_covers(outcome["value"], 32)
    assert b"".join(folded) == bytes(manager.journal)


@pytest.mark.parametrize("censuses", [2, 30])
def test_a_finished_turn_is_not_billed_for_later_censuses(manager, turn, monkeypatch, censuses):
    """The sampler ticks on for siblings while the turn's end drains and reads its journal."""

    def tick_on() -> None:
        for _ in range(5):
            turn.window.next_census_mono = 0.0
            turn.supervisor.sample_open_windows()

    drain, read = manager.drained_observation, manager.member_window_journal_delta

    def slow_drain(cursor):
        tick_on()
        return drain(cursor)

    def slow_read(spec, cursor):
        tick_on()
        return read(spec, cursor)

    turn.run_to(censuses)
    monkeypatch.setattr(manager, "drained_observation", slow_drain)
    monkeypatch.setattr(manager, "member_window_journal_delta", slow_read)

    report = turn.complete()

    assert report["state"] == "final"
    _assert_covers(report, censuses + 1)
    assert report["window"]["duration_ms"] == (censuses + 1) * 1_000


@pytest.mark.parametrize("fails", ["drain", "tail"])
def test_exits_that_may_be_missing_after_the_closing_census_are_reported(
    manager, turn, monkeypatch, fails
):
    turn.run_to(3)
    manager.drain_fails = fails == "drain"
    if fails == "tail":
        # The drained slice ends just after the closing census, and an exit follows it.
        sample = manager.member_window_request

        def closing_then_exit(spec, argv, *, timeout_s):
            result = sample(spec, argv, timeout_s=timeout_s)
            if argv[1] == "sample":
                size = len(manager.journal) - manager.cursor.offset
                monkeypatch.setattr(guest_observer, "MAX_OBSERVATION_BYTES", size)
                manager.append_journal(b'{"kind":"exit"}\n')
                manager.journal_gone = True
            return result

        monkeypatch.setattr(manager, "member_window_request", closing_then_exit)

    report = turn.complete()

    assert report["state"] == "final"
    _assert_covers(report, 4)
    assert report["cpu"]["status"] == "partial"


def _lifecycle(kind: str, tid: int, at_ns: int, **fields: int) -> bytes:
    record = {"version": 2, "kind": kind, "pid": tid, "tgid": tid, "ppid": 7, "comm": "tool"}
    record |= {"seq": 10**5 + at_ns // 10**6, "uid": UID, "mono_ns": at_ns, **fields}
    return json.dumps(record).encode() + b"\n"


def test_a_cut_slice_counts_what_a_whole_one_does(monkeypatch):
    """Whatever the bound: exits that settle after the closing census, and nothing the flush missed.

    One census was asked for before the turn ended and taken after its closing one.
    """
    guest = _LongTurnManager()
    guest.cursor = GuestObserverCursor(
        uid=UID,
        guest_boot_id="boot",
        guest_mono_ns=1_000 * SECOND,
        available=True,
        measurement_id="long-turn",
    )
    opened = guest.cursor.guest_mono_ns
    for seq in range(4):
        guest.census(seq)
    guest.append_journal(_lifecycle("fork", 9, opened + 3 * SECOND + 1))
    guest.census(5)
    guest.append_journal(
        _lifecycle("exit", 9, opened + 5 * SECOND + 1, counters=4)
        + _lifecycle("done", 9, opened + 5 * SECOND + 2, counters=1, cpu_ns=SECOND // 2)
    )
    # Number 4, late: its resident has worked on.
    late = bytearray()
    guest.journal, journal = late, guest.journal
    guest.census(6)
    guest.journal = journal + late.replace(b'"sample_seq":6', b'"sample_seq":4')
    flushed = len(guest.journal)

    def report(bound: int) -> dict[str, Any]:
        monkeypatch.setattr(guest_observer, "MAX_OBSERVATION_BYTES", bound)
        window = MemberWindow.opened(
            MemberWindowHandle("long-turn", UID, guest.cursor, 0.0, 0),
            MemberWindowSampler(run=lambda *_args: SimpleNamespace(returncode=0)),
            checkpoint_interval_s=15.0,
        )
        window.census_seq = 4
        assert window.number_closing_census() == 5
        del guest.journal[flushed:]
        drained = guest.drained_observation(guest.cursor)
        assert drained.slice_whole is (bound >= flushed)
        # After the drain's flush, so no turn of this window's.
        guest.append_journal(
            _lifecycle("fork", 10, opened + 7 * SECOND)
            + _lifecycle("exit", 10, opened + 8 * SECOND, counters=1, cpu_ns=SECOND)
        )
        window.read_tail(guest.member_window_journal_delta, None, drained)
        frozen = window.freeze(drained, 1)
        assert frozen is not None
        frozen["window"]["close_scan_ms"] = 0
        return frozen

    whole = report(flushed)

    # Five seconds of the resident's and the tool's half; not the sixth.
    assert whole["cpu"]["usec"] == 5_500_000
    assert whole["window"]["duration_ms"] == 5_000
    longest = max(len(line) for line in guest.journal.splitlines(keepends=True))
    for bound in range(longest, flushed, 7):
        assert report(bound) == whole, bound


def _opened_seconds_ago(handle: Any, seconds: float) -> Any:
    """The window as if it had been open that long on the host, which times one cut short."""
    return replace(handle, opened_host_mono=handle.opened_host_mono - seconds)
