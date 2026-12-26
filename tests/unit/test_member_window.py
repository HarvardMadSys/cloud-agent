"""The member-window reducer: every way one turn's work could be counted twice, or invented."""

from __future__ import annotations

import json
import pathlib
import sys
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from guest_serializer import run_serializer
from guest_window_counters import run_chooser

from cloud_agent.schemas.resources import WorkerTurnResourcesRequest
from cloud_agent_host.observe.guest_observer import GuestObservation, GuestObserverCursor
from cloud_agent_host.observe.member_resources import (
    NS_PER_TICK,
    STATUS_AVAILABLE,
    STATUS_PARTIAL,
    STATUS_UNAVAILABLE,
    WINDOW_ADDRESS_SPACES_DEDUPED,
    WINDOW_PSS,
    WINDOW_PSS_COMPLETE,
    WINDOW_READING_COMPLETE,
    CheckpointSchedule,
    MemberWindowHandle,
    MemberWindowReducer,
    MemberWindowSampler,
    ThreadExit,
    ThreadReading,
    WindowAccumulator,
    WindowSample,
    instance_key,
    parse_window_sample,
    parse_window_samples,
    reduce_window,
)
from cloud_agent_host.observe.member_window_census import MemberWindow

UID = 11001
MEASUREMENT = "00000000-0000-4000-8000-000000000001"
BOOT = "b0b1e2d3-0000-0000-0000-000000000000"
SECOND = 1_000_000_000
OPENED = 1_000 * SECOND
#: The guest's own bits that the host does not read.
WINDOW_CPU = 1 << 0
WINDOW_STORAGE_IO = 1 << 1
COMPLETE = WINDOW_CPU | WINDOW_STORAGE_IO | WINDOW_READING_COMPLETE
COMPLETE_PSS = WINDOW_PSS | WINDOW_PSS_COMPLETE | WINDOW_ADDRESS_SPACES_DEDUPED


def reading(
    tid: int, *, starttime: int = 100, cpu_ns: int | None = 0, born: bool = False
) -> ThreadReading:
    """One live task's reading; not ``born`` by default, like the resident agent."""
    return ThreadReading(
        instance=instance_key(boot_id=BOOT, starttime_ticks=starttime, tid=tid),
        cpu_ns=cpu_ns,
        born_in_window=born,
    )


def cycle(
    seq: int,
    *readings: ThreadReading,
    counters: int = COMPLETE | COMPLETE_PSS,
    mono_ns: int | None = None,
    pss_bytes: int | None = 0,
    pss_failed: int = 0,
) -> WindowSample:
    return WindowSample(
        sample_seq=seq,
        guest_mono_ns=mono_ns if mono_ns is not None else seq * SECOND,
        counters=counters,
        tasks=readings,
        address_spaces=1,
        pss_bytes=pss_bytes,
        pss_failed=pss_failed,
    )


def exit_of(
    tid: int,
    *,
    starttime: int = 100,
    cpu_ns: int | None = 0,
    mono_ns: int = SECOND,
    born_in_window: bool = True,
) -> ThreadExit:
    """One task's settled exit; born in the window by default, as its fork record would prove."""
    return ThreadExit(
        instance=instance_key(boot_id=BOOT, starttime_ticks=starttime, tid=tid),
        guest_mono_ns=mono_ns,
        cpu_ns=cpu_ns,
        born_in_window=born_in_window,
    )


def reducer() -> MemberWindowReducer:
    """A reducer whose window opened at the guest clock's origin."""
    return MemberWindowReducer(MEASUREMENT, 0)


def summary(window: MemberWindowReducer, *, duration_ms: int = 0):
    return window.summary(state="final", duration_ms=duration_ms, report_seq=1)


def journal_line(seq: int, *, cpu_ns: int, tid: int = 7, ticks: int | None = None) -> bytes:
    """One census of one task; a resident that predates the window unless ``ticks`` says more."""
    record = {
        "version": 2,
        "seq": seq,
        "kind": "window_sample",
        "mono_ns": OPENED + seq * SECOND,
        "measurement_id": MEASUREMENT,
        "uid": UID,
        "window": {
            "sample_seq": seq,
            "counters": COMPLETE | COMPLETE_PSS,
            "address_spaces": 1,
            "pss_bytes": 4096,
            "pss_failed": 0,
            "task_detail": [
                {
                    "tid": tid,
                    "tgid": tid,
                    "uid": UID,
                    "starttime": (OPENED - 60 * SECOND) // NS_PER_TICK if ticks is None else ticks,
                    "cpu_ns": cpu_ns,
                    "counters": WINDOW_CPU,
                }
            ],
        },
    }
    return json.dumps(record).encode() + b"\n"


def lifecycle(kind: str, *, seconds: float, tid: int = 9, **fields: int) -> bytes:
    record = {
        "kind": kind,
        "pid": tid,
        "tgid": tid,
        "uid": UID,
        "mono_ns": OPENED + int(seconds * SECOND),
        **fields,
    }
    return json.dumps(record).encode() + b"\n"


class TestLiveEstimate:
    """A cumulative reading is charged by its growth, never by its value."""

    def test_a_new_instance_does_not_donate_its_history_to_the_window(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7, cpu_ns=SECOND)))
        window.observe_sample(
            cycle(1, reading(7, cpu_ns=1_100_000_000), reading(9, starttime=500, cpu_ns=9 * SECOND))
        )
        window.observe_sample(
            cycle(
                2,
                reading(7, cpu_ns=1_200_000_000),
                reading(9, starttime=500, cpu_ns=9_100_000_000),
            )
        )

        # 0.2 s of resident work plus 0.1 s of the child's, not 9.3 s.
        assert summary(window)["cpu"]["usec"] == 300_000

    def test_an_instance_that_disappears_is_not_negative_work(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7, cpu_ns=5 * SECOND), reading(9, cpu_ns=1_000)))
        window.observe_sample(cycle(1, reading(7, cpu_ns=6 * SECOND), reading(9, cpu_ns=2_000)))
        window.observe_sample(cycle(2, reading(7, cpu_ns=6_500_000_000)))

        assert summary(window)["cpu"]["usec"] == 1_500_001

    def test_an_incomplete_cycle_cannot_move_a_total(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7, cpu_ns=SECOND)))
        window.observe_sample(cycle(1, reading(7, cpu_ns=9 * SECOND), counters=WINDOW_CPU))

        cpu = summary(window)["cpu"]

        assert (cpu["usec"], cpu["status"]) == (0, STATUS_PARTIAL)
        assert "sampling_over_budget" in cpu["reason_codes"]

    def test_a_counter_that_falls_is_refused_rather_than_reconciled(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7, cpu_ns=5 * SECOND)))
        window.observe_sample(cycle(1, reading(7, cpu_ns=SECOND)))

        cpu = summary(window)["cpu"]

        assert (cpu["usec"], cpu["status"]) == (0, STATUS_PARTIAL)
        assert "counter_regressed" in cpu["reason_codes"]


class TestExitEstimate:
    """A settled exit is the kernel's final word for exactly one instance."""

    def test_an_exit_is_counted_once_even_when_delivered_twice(self) -> None:
        window = reducer()
        window.observe_exit(exit_of(42, cpu_ns=250_000_000))
        window.observe_exit(exit_of(42, cpu_ns=250_000_000))

        assert summary(window)["cpu"]["usec"] == 250_000

    def test_a_short_lived_process_is_measured_without_any_census(self) -> None:
        """Two that shared a TID at different times are two instances."""
        window = reducer()
        window.observe_exit(exit_of(42, starttime=100, cpu_ns=100_000))
        window.observe_exit(exit_of(42, starttime=200, cpu_ns=300_000))

        cpu = summary(window)["cpu"]

        assert (cpu["usec"], cpu["status"]) == (400, STATUS_AVAILABLE)

    def test_an_unproven_exit_is_refused_rather_than_charged_in_full(self) -> None:
        """A resident that ran for ninety seconds before this window must not bill them to it."""
        window = reducer()
        window.observe_exit(exit_of(7, starttime=500, cpu_ns=90 * SECOND, born_in_window=False))

        cpu = summary(window, duration_ms=2_000)["cpu"]

        assert (cpu["usec"], cpu["status"]) == (None, STATUS_UNAVAILABLE)
        assert "missing_thread_baseline" in cpu["reason_codes"]

    def test_an_incomplete_opening_census_cannot_donate_a_lifetime(self) -> None:
        window = reducer()
        window.observe_sample(
            cycle(0, reading(7, starttime=500, cpu_ns=90 * SECOND), counters=WINDOW_CPU)
        )
        window.observe_exit(
            exit_of(7, starttime=500, cpu_ns=91 * SECOND, mono_ns=2 * SECOND, born_in_window=False)
        )

        cpu = summary(window, duration_ms=2_000)["cpu"]

        assert (cpu["usec"], cpu["status"]) == (None, STATUS_UNAVAILABLE)
        assert "missing_thread_baseline" in cpu["reason_codes"]

    def test_a_refused_instance_does_not_poison_the_rest_of_the_window(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7, starttime=500, cpu_ns=90_000_000_000)))
        window.observe_sample(cycle(1, reading(7, starttime=500, cpu_ns=90_500_000_000)))
        window.observe_exit(exit_of(8, starttime=400, cpu_ns=30 * SECOND, born_in_window=False))

        cpu = summary(window)["cpu"]

        assert (cpu["usec"], cpu["status"]) == (500_000, STATUS_PARTIAL)
        assert "missing_thread_baseline" in cpu["reason_codes"]

    def test_a_proven_birth_still_closes_a_range_it_opened(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(9, starttime=5, cpu_ns=100_000, born=True)))
        window.observe_exit(exit_of(9, starttime=5, cpu_ns=400_000, born_in_window=False))

        assert summary(window)["cpu"]["usec"] == 400

    def test_ring_loss_marks_the_metric_partial(self) -> None:
        window = reducer()
        window.observe_exit(exit_of(99, cpu_ns=400_000))
        window.note_ring_loss(3)

        cpu = summary(window)["cpu"]

        assert cpu["status"] == STATUS_PARTIAL
        assert "ring_loss" in cpu["reason_codes"]

    @pytest.mark.parametrize(
        ("settled_ns", "usec"), [(1_200_000_000, 800_000), (2_600_000_000, 1_600_000)]
    )
    def test_a_process_that_ran_and_exited_is_charged_once(
        self, settled_ns: int, usec: int
    ) -> None:
        """The settled exit adds only what the readings had not covered, and never takes away."""
        window = reducer()
        window.observe_sample(cycle(0, reading(99, cpu_ns=1_000_000_000)))
        window.observe_sample(cycle(1, reading(99, cpu_ns=1_800_000_000)))
        window.observe_exit(exit_of(99, cpu_ns=settled_ns, mono_ns=2_500_000_000))

        assert summary(window)["cpu"]["usec"] == usec


class TestMemory:
    """The peak is a maximum over complete cycles, and nothing else."""

    def test_staggered_peaks_are_compared_not_added(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7), pss_bytes=1 << 30))
        window.observe_sample(cycle(1, reading(8, starttime=500), pss_bytes=1 << 30))

        assert summary(window)["memory"]["peak_bytes"] == 1 << 30

    def test_an_incomplete_cycle_cannot_set_the_peak(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7), pss_bytes=1_000))
        window.observe_sample(
            cycle(1, reading(7), pss_bytes=999_999, counters=COMPLETE | WINDOW_PSS, pss_failed=1)
        )

        memory = summary(window)["memory"]

        assert (memory["peak_bytes"], memory["status"]) == (1_000, STATUS_PARTIAL)
        assert (memory["valid_samples"], memory["expected_samples"]) == (1, 2)

    def test_no_complete_cycle_means_no_peak(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7), pss_bytes=None, counters=COMPLETE, pss_failed=2))

        memory = summary(window)["memory"]

        assert (memory["peak_bytes"], memory["status"]) == (None, STATUS_UNAVAILABLE)

    def test_unproven_address_space_sharing_degrades_the_metric(self) -> None:
        """Without a dedup proof the sum may count one mapping twice."""
        window = reducer()
        window.observe_sample(
            cycle(0, reading(7), pss_bytes=1_000, counters=WINDOW_PSS | WINDOW_PSS_COMPLETE)
        )

        memory = summary(window)["memory"]

        assert memory["status"] == STATUS_PARTIAL
        assert "address_space_share_unverified" in memory["reason_codes"]

    def test_a_missing_cycle_makes_the_plan_short(self) -> None:
        window = reducer()
        window.observe_sample(cycle(0, reading(7)))
        window.observe_sample(cycle(4, reading(7)))

        memory = summary(window)["memory"]

        assert (memory["expected_samples"], memory["max_gap_ms"]) == (5, 4_000)
        assert "sampling_over_budget" in memory["reason_codes"]


class TestWindowShape:
    """What the snapshot says about the window, not about the numbers."""

    @pytest.fixture
    def measured_to_12_s(self) -> MemberWindowReducer:
        window = reducer()
        window.observe_sample(cycle(0, reading(7, cpu_ns=1_000_000), mono_ns=0))
        window.observe_sample(cycle(1, reading(7, cpu_ns=2_000_000), mono_ns=12 * SECOND))
        return window

    def test_a_missing_tail_is_reported_as_a_gap_not_a_shorter_window(
        self, measured_to_12_s: MemberWindowReducer
    ) -> None:
        result = summary(measured_to_12_s, duration_ms=130_000)

        assert result["window"]["duration_ms"] == 130_000
        assert result["window"]["observed_through_ms"] == 12_000
        assert result["state"] == "collecting"
        for metric in (result["cpu"], result["memory"]):
            assert metric["status"] == STATUS_PARTIAL
            assert "window_prefix_retained" in metric["reason_codes"]

    def test_a_window_that_ended_where_it_was_measured_stays_complete(
        self, measured_to_12_s: MemberWindowReducer
    ) -> None:
        result = summary(measured_to_12_s, duration_ms=12_000)

        assert result["state"] == "final"
        assert result["window"]["duration_ms"] == 12_000
        assert result["window"]["observed_through_ms"] == 12_000
        assert result["cpu"]["status"] == STATUS_AVAILABLE

    def test_no_readings_at_all_is_unavailable_not_zero(self) -> None:
        result = summary(reducer())

        assert (result["cpu"]["usec"], result["cpu"]["status"]) == (None, STATUS_UNAVAILABLE)
        assert result["memory"]["peak_bytes"] is None

    @pytest.mark.parametrize("tasks", [(reading(7),), ()], ids=["idle-task", "no-task"])
    def test_a_proven_zero_is_zero(self, tasks: tuple[ThreadReading, ...]) -> None:
        window = reducer()
        window.observe_sample(cycle(0, *tasks))

        result = summary(window)

        assert (result["cpu"]["usec"], result["cpu"]["status"]) == (0, STATUS_AVAILABLE)
        assert result["memory"]["peak_bytes"] == 0


class TestJournalParsing:
    """Reading the guest's records without inventing what is not there."""

    def record(self, **overrides: object) -> dict[str, object]:
        record = json.loads(journal_line(3, cpu_ns=5 * SECOND))
        record["window"].update(overrides)
        return record

    def parse(self, record: dict[str, object]) -> WindowSample | None:
        return parse_window_sample(record, boot_id=BOOT, opened_guest_mono_ns=OPENED)

    def parse_all(self, payload: bytes, measurement_id: str = MEASUREMENT) -> list[WindowSample]:
        return parse_window_samples(
            payload, measurement_id=measurement_id, boot_id=BOOT, opened_guest_mono_ns=OPENED
        )

    def test_a_record_that_is_not_a_readable_cycle_is_skipped(self) -> None:
        assert self.parse(self.record() | {"kind": "exit"}) is None
        assert self.parse(self.record(sample_seq=None)) is None

    def test_a_task_entry_without_a_start_time_is_skipped(self) -> None:
        parsed = self.parse(self.record(task_detail=[{"tid": 7, "tgid": 7, "cpu_ns": 5}]))

        assert parsed is not None
        assert parsed.tasks == ()

    def test_only_this_measurements_readable_lines_are_read(self) -> None:
        """A fork sibling's cycles share the journal and must not contribute."""
        theirs = json.dumps(self.record(sample_seq=0) | {"measurement_id": "sibling"}).encode()
        mine = json.dumps(self.record()).encode()

        samples = self.parse_all(b'{"kind": "window_sample"\n' + theirs + b"\n" + mine + b"\n")

        assert [item.sample_seq for item in samples] == [3]

    def test_cycles_are_ordered_by_the_requester_s_counter(self) -> None:
        samples = self.parse_all(b"".join(journal_line(seq, cpu_ns=1) for seq in (2, 0, 1)))

        assert [item.sample_seq for item in samples] == [0, 1, 2]

    def test_the_host_reads_back_what_the_guest_wrote(self, tmp_path: pathlib.Path) -> None:
        """The bytes come from ``journal_window_sample``, compiled out of ``guest-observer.c``."""
        empty, busy = self.parse_all(run_serializer(tmp_path), "measurement-1")

        assert (empty.sample_seq, empty.tasks) == (0, ())
        assert busy.sample_seq == 1
        assert {task.instance.rpartition(":")[2] for task in busy.tasks} == {"7", "8"}
        assert (busy.address_spaces, busy.pss_bytes) == (2, 8192)


class TestTheGuestCycleBits:
    """What one census claims about itself, from ``window_counter_bits`` in ``guest-observer.c``.

    The host gates every per-instance range on ``FI_WINDOW_READING_COMPLETE``, so whatever sets
    that bit decides whether a turn is measured at all.
    """

    @pytest.fixture(scope="class")
    @classmethod
    def cycle_bits(cls, tmp_path_factory: pytest.TempPathFactory) -> dict[str, int]:
        return run_chooser(tmp_path_factory.mktemp("guest-window-counters"))

    @pytest.mark.parametrize(
        ("case", "present", "absent"),
        [
            # A kernel without task I/O accounting still measures CPU.
            ("io_unaccounted", WINDOW_READING_COMPLETE | WINDOW_CPU, WINDOW_STORAGE_IO),
            ("empty_member", WINDOW_READING_COMPLETE, WINDOW_PSS),
            ("cpu_unread", 0, WINDOW_READING_COMPLETE | WINDOW_CPU),
            ("pss_failed", WINDOW_READING_COMPLETE, WINDOW_PSS_COMPLETE),
        ],
    )
    def test_each_metric_has_its_own_bit(
        self, cycle_bits: dict[str, int], case: str, present: int, absent: int
    ) -> None:
        assert cycle_bits[case] & present == present
        assert cycle_bits[case] & absent == 0

    def test_the_host_advances_a_cycle_the_guest_calls_complete(
        self, cycle_bits: dict[str, int]
    ) -> None:
        window = reducer()
        bits = cycle_bits["io_unaccounted"]
        window.observe_sample(cycle(0, reading(7, cpu_ns=1_000_000_000), counters=bits))
        window.observe_sample(cycle(1, reading(7, cpu_ns=1_400_000_000), counters=bits))

        cpu = summary(window)["cpu"]

        assert cpu["usec"] == 400_000
        assert "sampling_over_budget" not in cpu["reason_codes"]


class TestTheClosedWindow:
    """``reduce_window``, as the supervisor calls it."""

    def reduce(self, payload: bytes, *, duration_ms: int = 0):
        samples = parse_window_samples(
            payload, measurement_id=MEASUREMENT, boot_id=BOOT, opened_guest_mono_ns=OPENED
        )
        return reduce_window(
            uid=UID,
            measurement_id=MEASUREMENT,
            boot_id=BOOT,
            samples=samples,
            journal_payload=payload,
            opened_guest_mono_ns=OPENED,
            lost_events=0,
            duration_ms=duration_ms,
            report_seq=1,
            open_scan_ms=0,
            close_scan_ms=0,
        )

    def test_a_child_born_inside_the_window_is_not_baselined_away(self) -> None:
        ticks = (OPENED + 2 * SECOND) // NS_PER_TICK
        result = self.reduce(
            journal_line(1, tid=50, ticks=ticks, cpu_ns=900_000_000)
            + journal_line(2, tid=50, ticks=ticks, cpu_ns=1_000_000_000)
        )

        assert (result["cpu"]["usec"], result["cpu"]["status"]) == (1_000_000, STATUS_AVAILABLE)

    def test_a_resident_task_is_still_baselined(self) -> None:
        result = self.reduce(
            journal_line(1, cpu_ns=90_000_000_000) + journal_line(2, cpu_ns=90_500_000_000)
        )

        assert result["cpu"]["usec"] == 500_000

    def test_the_prefix_report_is_accepted_by_the_api_schema(self) -> None:
        """A report the API refuses would leave the turn unreported entirely."""
        snapshot = self.reduce(journal_line(1, cpu_ns=1_000_000), duration_ms=60_000)
        # As the census completes it: this sandbox has no CPU quota.
        snapshot["cpu"]["capacity_cores"] = None

        assert snapshot["state"] == "collecting"
        assert snapshot["window"]["duration_ms"] == 60_000
        assert snapshot["window"]["observed_through_ms"] < 60_000
        WorkerTurnResourcesRequest.model_validate(snapshot)


class TestClosingAWindow:
    """The guest reads the last census before the host can close the window and count its time."""

    CLOSING = 3

    def freeze(self, *censuses: int) -> dict:
        """The final report of a turn whose journal holds ``censuses``, frozen half a second on."""
        journal = b"".join(journal_line(seq, cpu_ns=(seq + 1) * SECOND) for seq in censuses)
        cursor = GuestObserverCursor(
            uid=UID, offset=0, guest_boot_id=BOOT, available=True, guest_mono_ns=OPENED
        )
        handle = MemberWindowHandle(
            measurement_id=MEASUREMENT,
            uid=UID,
            cursor=cursor,
            opened_host_mono=time.monotonic() - self.CLOSING - 0.5,
            open_scan_ms=5,
        )
        window = MemberWindow.opened(
            handle,
            MemberWindowSampler(run=lambda _argv, _timeout_s: SimpleNamespace(returncode=0)),
            checkpoint_interval_s=15.0,
        )
        window.census_seq = self.CLOSING - 1
        assert window.number_closing_census() == self.CLOSING
        observation = GuestObservation(
            source="guest",
            complete=True,
            lost_events=0,
            truncated=False,
            window_samples=tuple(
                parse_window_samples(
                    journal,
                    measurement_id=MEASUREMENT,
                    boot_id=BOOT,
                    opened_guest_mono_ns=OPENED,
                )
            ),
            journal_payload=journal,
        )
        report = window.freeze(observation, 1)
        assert report is not None
        WorkerTurnResourcesRequest.model_validate(report)
        return report

    def test_a_window_with_its_closing_census_is_final(self) -> None:
        report = self.freeze(0, 1, 2, self.CLOSING)

        assert report["state"] == "final"
        assert report["window"]["duration_ms"] == report["window"]["observed_through_ms"] == 3_000
        assert (report["cpu"]["usec"], report["cpu"]["status"]) == (3_000_000, STATUS_AVAILABLE)
        assert report["memory"]["status"] == STATUS_AVAILABLE

    def test_a_window_without_its_closing_census_is_a_prefix_of_the_turn(self) -> None:
        report = self.freeze(0, 1, 2)

        assert report["state"] == "collecting"
        assert report["window"]["observed_through_ms"] == 2_000
        assert report["window"]["duration_ms"] >= 3_500
        assert "window_prefix_retained" in report["cpu"]["reason_codes"]


class TestTheRunningAccumulator:
    """A crash must keep what was already measured, exactly once."""

    @pytest.fixture
    def window(self) -> WindowAccumulator:
        return WindowAccumulator(
            uid=UID, measurement_id=MEASUREMENT, opened_guest_mono_ns=OPENED, boot_id=BOOT
        )

    def census(self, window: WindowAccumulator, *, journal_offset: int = 0) -> MemberWindow:
        return MemberWindow(
            handle=SimpleNamespace(measurement_id=MEASUREMENT),  # type: ignore[arg-type]
            sampler=None,  # type: ignore[arg-type]
            accumulator=window,
            checkpoints=CheckpointSchedule(interval_s=15.0),
            journal_offset=journal_offset,
        )

    CURSOR = GuestObserverCursor(uid=UID, offset=0, guest_boot_id=BOOT, available=True)

    def test_replaying_the_same_bytes_cannot_inflate_the_total(
        self, window: WindowAccumulator
    ) -> None:
        first = journal_line(0, cpu_ns=SECOND)
        second = journal_line(1, cpu_ns=2 * SECOND)
        window.consume(first + second)
        before = window.snapshot(duration_ms=30_000, report_seq=1)
        window.consume(second)
        after = window.snapshot(duration_ms=30_000, report_seq=2)

        assert before["cpu"]["usec"] == after["cpu"]["usec"] == 1_000_000

    def test_a_slice_that_cannot_be_folded_is_skipped_once_and_reported(
        self,
        window: WindowAccumulator,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Reading it again would fail again, so the window goes on past it and says so."""
        census = self.census(window)
        journal = journal_line(0, cpu_ns=SECOND)
        offsets: list[int] = []

        def read(_spec: object, scoped: GuestObserverCursor) -> tuple[bytes, int]:
            offsets.append(scoped.offset)
            return journal[scoped.offset :], len(journal)

        def broken(_payload: bytes) -> list[ThreadExit]:
            raise RuntimeError("cannot fold")

        with monkeypatch.context() as patched:
            patched.setattr(window._exits, "consume", broken)
            assert census.consume_journal(read, None, self.CURSOR) == 0
        assert "shared_member_window_slice_skipped" in [
            getattr(record, "event", None) for record in caplog.records
        ]
        skipped = len(journal)
        assert census.journal_offset == skipped

        journal += journal_line(1, cpu_ns=2 * SECOND)
        assert census.consume_journal(read, None, self.CURSOR) == 1
        assert offsets == [0, skipped]
        # The slice may have held exits, so the total cannot be complete.
        snapshot = window.snapshot(duration_ms=30_000, report_seq=1)
        assert snapshot["cpu"]["status"] == STATUS_PARTIAL

    def test_a_read_that_fails_is_tried_again_from_the_same_offset(
        self, window: WindowAccumulator
    ) -> None:
        census = self.census(window, journal_offset=7)

        def failing(_spec: object, _cursor: GuestObserverCursor) -> tuple[bytes, int]:
            raise OSError("no answer")

        with pytest.raises(OSError, match="no answer"):
            census.consume_journal(failing, None, self.CURSOR)
        assert census.journal_offset == 7

    def test_a_checkpoint_carries_the_cycles_consumed_so_far(
        self, window: WindowAccumulator
    ) -> None:
        window.consume(journal_line(0, cpu_ns=SECOND))
        first = window.snapshot(duration_ms=30_000, report_seq=1)
        window.consume(journal_line(1, cpu_ns=2 * SECOND))
        second = window.snapshot(duration_ms=30_000, report_seq=2)

        assert (first["cpu"]["usec"], first["memory"]["peak_bytes"]) == (0, 4096)
        assert second["cpu"]["usec"] == 1_000_000
        assert first["state"] == second["state"] == "collecting"

    def test_a_census_and_its_exit_in_different_slices_are_one_instance(
        self, window: WindowAccumulator
    ) -> None:
        window.consume(journal_line(0, tid=9, cpu_ns=SECOND))
        window.consume(lifecycle("exit", seconds=2, counters=1, cpu_ns=SECOND))

        # The census was the baseline and the exit restates it.
        assert window.snapshot(duration_ms=30_000, report_seq=1)["cpu"]["usec"] == 0

    def test_a_done_record_after_its_exit_is_still_counted(self, window: WindowAccumulator) -> None:
        """The exit has no CPU; the scheduler's runtime arrives in a later slice."""
        window.consume(
            lifecycle("fork", seconds=0.5) + lifecycle("exit", seconds=1, counters=4, cpu_ns=0)
        )
        between = window.snapshot(duration_ms=30_000, report_seq=1)["cpu"]
        assert between["reason_codes"] == ["missing_thread_baseline"]

        window.consume(lifecycle("done", seconds=1, counters=1, cpu_ns=700_000_000))
        cpu = window.snapshot(duration_ms=30_000, report_seq=2)["cpu"]
        assert (cpu["usec"], cpu["status"], cpu["reason_codes"]) == (700_000, "available", [])
