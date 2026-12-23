"""How the exit tracker names each task life and merges its exit records.

The journal records it reads describe tasks inside the sandbox. A field it
cannot read has to drop that record or that entry, never change another task.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from cloud_agent_host.observe.member_resources import (
    EXIT_COUNTER_CPU,
    NS_PER_TICK,
    ExitTracker,
    ThreadExit,
    instance_key,
)

BOOT = "b0b1e2d3-0000-0000-0000-000000000000"
MEASUREMENT = "exit-tracker-measurement"
UID = 11001
TID = 50
#: Every value the tracker must refuse where it expects a non-negative integer.
UNREADABLE = [None, True, -1, 1.5, "50", [50], {"value": 50}]


def tracker() -> ExitTracker:
    return ExitTracker(boot_id=BOOT, measurement_id=MEASUREMENT, uid=UID)


def journal(*records: Any) -> bytes:
    return ("\n".join(json.dumps(record) for record in records) + "\n").encode()


def task_record(kind: str, *, tick: int, **fields: Any) -> dict[str, Any]:
    """A fork, exit or done record for one task, stamped at a clock tick."""
    record = {"kind": kind, "pid": TID, "tgid": TID, "uid": UID, "mono_ns": tick * NS_PER_TICK}
    return record | fields


def settled(kind: str, *, tick: int, **fields: Any) -> dict[str, Any]:
    """An exit or done record whose CPU is accounted."""
    return task_record(kind, tick=tick, **({"counters": EXIT_COUNTER_CPU, "cpu_ns": 700} | fields))


def census(*entries: Any, measurement_id: str = MEASUREMENT) -> dict[str, Any]:
    return {
        "kind": "window_sample",
        "measurement_id": measurement_id,
        "mono_ns": 1,
        "window": {"task_detail": list(entries)},
    }


def entry(starttime: Any, **fields: Any) -> dict[str, Any]:
    return {"tid": TID, "tgid": TID, "starttime": starttime} | fields


def key(starttime_ticks: int, tid: int = TID) -> str:
    return instance_key(boot_id=BOOT, starttime_ticks=starttime_ticks, tid=tid)


def only(events: list[ThreadExit]) -> ThreadExit:
    assert len(events) == 1
    return events[0]


class TestCensusRecords:
    """A census says which life a task number carries."""

    def test_the_census_start_time_names_the_exit(self) -> None:
        event = only(tracker().consume(journal(census(entry(7)), settled("done", tick=90))))

        assert event.instance == key(7)
        assert event.born_in_window is False

    def test_a_repeated_census_keeps_the_life_and_its_proof_of_birth(self) -> None:
        event = only(
            tracker().consume(
                journal(
                    task_record("fork", tick=7),
                    census(entry(7)),
                    census(entry(7)),
                    settled("done", tick=90),
                )
            )
        )

        assert event.instance == key(7)
        assert event.born_in_window is True

    def test_a_corrected_start_time_renames_a_running_life_and_keeps_its_proof(self) -> None:
        event = only(
            tracker().consume(
                journal(task_record("fork", tick=8), census(entry(7)), settled("done", tick=90))
            )
        )

        assert event.instance == key(7)
        assert event.born_in_window is True

    def test_a_new_start_time_after_an_exit_is_a_second_unproven_life(self) -> None:
        events = tracker().consume(
            journal(
                task_record("fork", tick=7),
                settled("exit", tick=20),
                settled("done", tick=20),
                census(entry(40)),
                settled("done", tick=90),
            )
        )

        assert [(event.instance, event.born_in_window) for event in events] == [
            (key(7), True),
            (key(40), False),
        ]

    def test_a_corrected_start_time_drops_the_record_under_the_old_name(self) -> None:
        """A done record that came before any exit leaves the life running."""
        events = tracker().consume(
            journal(
                task_record("fork", tick=8),
                settled("done", tick=20),
                census(entry(7)),
                settled("done", tick=21),
            )
        )

        assert only(events).instance == key(7)

    def test_another_measurements_census_is_ignored(self) -> None:
        event = only(
            tracker().consume(
                journal(census(entry(7), measurement_id="sibling"), settled("done", tick=90))
            )
        )

        assert event.instance == key(90)

    @pytest.mark.parametrize("window", [None, "window", [], {}, {"task_detail": {"tid": TID}}])
    def test_a_census_without_a_task_list_is_ignored(self, window: Any) -> None:
        record = census() | {"window": window}

        event = only(tracker().consume(journal(record, settled("done", tick=90))))

        assert event.instance == key(90)

    @pytest.mark.parametrize("field", ["tid", "tgid", "starttime"])
    @pytest.mark.parametrize("value", UNREADABLE)
    def test_an_unreadable_entry_is_skipped_and_the_next_one_is_read(
        self, field: str, value: Any
    ) -> None:
        record = census("not an entry", entry(3) | {field: value}, entry(7))

        event = only(tracker().consume(journal(record, settled("done", tick=90))))

        assert event.instance == key(7)


class TestForkRecords:
    """A fork record starts a life, or proves when a known one started."""

    def test_a_fork_after_the_census_proves_the_life_without_renaming_it(self) -> None:
        event = only(
            tracker().consume(
                journal(census(entry(7)), task_record("fork", tick=8), settled("done", tick=90))
            )
        )

        assert event.instance == key(7)
        assert event.born_in_window is True

    def test_proof_that_arrives_after_the_first_record_reaches_the_merged_exit(self) -> None:
        event = only(
            tracker().consume(
                journal(
                    settled("done", tick=20),
                    task_record("fork", tick=19),
                    settled("done", tick=20),
                )
            )
        )

        assert event.instance == key(20)
        assert event.born_in_window is True


class TestExitRecords:
    """Exit and done records for one life become one event."""

    def test_the_latest_time_and_cpu_are_merged(self) -> None:
        event = only(
            tracker().consume(
                journal(
                    settled("exit", tick=20, cpu_ns=0),
                    task_record("done", tick=19, counters=EXIT_COUNTER_CPU, cpu_ns=900),
                )
            )
        )

        assert event == ThreadExit(
            instance=key(20),
            guest_mono_ns=20 * NS_PER_TICK,
            cpu_ns=900,
            born_in_window=False,
        )

    def test_a_done_record_without_cpu_keeps_the_exit_records(self) -> None:
        event = only(
            tracker().consume(journal(settled("exit", tick=20), task_record("done", tick=21)))
        )

        assert event.cpu_ns == 700
        assert event.guest_mono_ns == 21 * NS_PER_TICK

    @pytest.mark.parametrize("counters", [0, 1 << 1, *UNREADABLE])
    def test_a_counter_the_kernel_did_not_account_is_absent(self, counters: Any) -> None:
        event = only(tracker().consume(journal(settled("done", tick=20, counters=counters))))

        assert event.cpu_ns is None

    def test_a_second_exit_without_a_fork_is_a_second_life(self) -> None:
        events = tracker().consume(
            journal(
                settled("exit", tick=20),
                settled("done", tick=20),
                settled("exit", tick=60),
                settled("done", tick=60),
            )
        )

        assert [event.instance for event in events] == [key(20), key(60)]

    def test_an_exit_is_reported_at_once_and_again_when_its_done_record_arrives(self) -> None:
        window = tracker()

        assert only(window.consume(journal(settled("exit", tick=20, cpu_ns=0)))).cpu_ns == 0
        assert window.consume(b"") == []
        restated = only(window.consume(journal(settled("done", tick=20, cpu_ns=900))))
        assert (restated.instance, restated.cpu_ns) == (key(20), 900)

    @pytest.mark.parametrize("field", ["pid", "tgid", "mono_ns", "uid"])
    @pytest.mark.parametrize("value", UNREADABLE)
    def test_a_record_without_a_readable_identity_is_ignored(self, field: str, value: Any) -> None:
        assert tracker().consume(journal(settled("done", tick=20, **{field: value}))) == []

    def test_another_users_exit_is_ignored(self) -> None:
        assert tracker().consume(journal(settled("done", tick=20, uid=UID + 1))) == []

    @pytest.mark.parametrize("kind", [None, "exec", 1, ["exit"], {"kind": "exit"}])
    def test_an_unknown_kind_is_ignored(self, kind: Any) -> None:
        window = tracker()

        assert window.consume(journal(settled("done", tick=20) | {"kind": kind})) == []
        assert only(window.consume(journal(settled("done", tick=30)))).instance == key(30)

    def test_damaged_lines_do_not_hide_the_next_record(self) -> None:
        payload = b"\n  \n{cut\n\xff\xfe\n[1]\n" + journal(settled("done", tick=20))

        assert only(tracker().consume(payload)).instance == key(20)


class TestSlices:
    """What one slice hands over, whatever the slices before it held."""

    def test_only_the_exits_a_slice_changed_are_reported(self) -> None:
        window = tracker()
        window.consume(journal(*(settled("done", tick=20, pid=tid) for tid in range(60, 70))))

        repeated = window.consume(journal(settled("done", tick=20, pid=61)))
        restated = window.consume(journal(settled("done", tick=20, pid=62, cpu_ns=900)))

        assert repeated == []
        assert (only(restated).instance, only(restated).cpu_ns) == (key(20, 62), 900)

    def test_a_reported_life_renamed_by_a_census_is_reported_under_its_new_name(self) -> None:
        window = tracker()
        window.consume(journal(task_record("fork", tick=8), settled("done", tick=20)))

        # Recorded and renamed in one slice, then recorded again under the new name.
        assert window.consume(journal(settled("done", tick=21, cpu_ns=800), census(entry(7)))) == []
        event = only(window.consume(journal(settled("done", tick=22, cpu_ns=900))))
        assert (event.instance, event.cpu_ns, event.born_in_window) == (key(7), 900, True)
