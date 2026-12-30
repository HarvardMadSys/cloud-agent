"""Reduce a member's live censuses and exit events into one window summary.

One window is one member activation: the resident agent and its tools, under one member UID, for
exactly as long as the platform runs that turn. The live census is the only way a long-lived process
is measured while it works; the kernel's settled exit is the only way a process born and died
between two censuses is measured at all.

Both advance the same cumulative CPU counter of each stable task instance, and an instance is
charged only its growth beyond its last trusted reading, so nothing is counted twice. A task proven
to have started inside the window is charged from its first reading. For one that may predate it,
the first reading is only a baseline, and an exit without that baseline contributes nothing.

Missing counters, lost events, incomplete collection and counter regressions are reported, never
repaired with zero. Memory is the peak of complete member PSS samples.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cloud_agent_host.guest_json import load_guest_json

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from cloud_agent_host.observe.guest_observer import GuestObserverCursor

MEMBER_WINDOW_SOURCE = "kata-guest-member-window-v1"
MEMBER_WINDOW_SCOPE = "member_execution_window"
MEMBER_WINDOW_SCHEMA_VERSION = 1
#: The planned census period, which the wire reports with each window.
MEMBER_WINDOW_SAMPLE_INTERVAL_MS = 1000

#: Per-cycle bits mirrored from the guest helper's ``fi_window_counter``.
WINDOW_PSS = 1 << 2
WINDOW_PSS_COMPLETE = 1 << 3
WINDOW_ADDRESS_SPACES_DEDUPED = 1 << 4
WINDOW_TRUNCATED = 1 << 5
WINDOW_READING_COMPLETE = 1 << 6

#: The bit of ``fi_process_counter`` saying that an exit record's CPU is accounted. A clear bit means
#: absent, never zero.
EXIT_COUNTER_CPU = 1 << 0

#: Task start times are in clock ticks. USER_HZ is 100 on every kernel this platform deploys.
USER_HZ = 100
NS_PER_TICK = 1_000_000_000 // USER_HZ

STATUS_AVAILABLE = "available"
STATUS_PARTIAL = "partial"
STATUS_UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class ThreadReading:
    """One live task's cumulative CPU at one census.

    ``instance`` is the task's stable identity (:func:`instance_key`), so a recycled TID can never
    inherit the earlier thread's baseline.
    """

    instance: str
    cpu_ns: int | None = None
    #: Whether the kernel's own start time for the task falls inside the window.
    born_in_window: bool = False


@dataclass(frozen=True)
class WindowSample:
    """One census cycle of one member window, with one entry per live task.

    Totals alone could not tell a member's own growth from a child's arrival, and that child's life
    would be charged again at its exit.
    """

    sample_seq: int
    guest_mono_ns: int
    counters: int
    tasks: tuple[ThreadReading, ...] = ()
    address_spaces: int = 0
    pss_bytes: int | None = None
    pss_failed: int = 0

    @property
    def pss_is_complete(self) -> bool:
        """Whether every member address space was read in this cycle."""
        return (
            self.counters & WINDOW_PSS != 0
            and self.counters & WINDOW_PSS_COMPLETE != 0
            and self.address_spaces > 0
            and self.pss_failed == 0
        )

    @property
    def readings_are_complete(self) -> bool:
        """Whether every task answered its scheduler counter; true too for a member with no task.

        A cycle that missed a task can neither open nor close an instance's range.
        """
        return self.counters & WINDOW_READING_COMPLETE != 0


@dataclass(frozen=True)
class ThreadExit:
    """The kernel's final accounting for one task; ``cpu_ns`` is None when it was not accounted."""

    instance: str
    guest_mono_ns: int
    cpu_ns: int | None = None
    #: Whether this window watched the task start. The kernel reports a lifetime, which is this
    #: window's work only then; an unproven birth is never assumed.
    born_in_window: bool = False


@dataclass
class _ThreadState:
    """What one task instance has been charged so far."""

    #: The last trusted cumulative value.
    cpu_ns: int | None = None
    closed: bool = False
    born_in_window: bool = False


@dataclass
class MemberWindowReducer:
    """Fold one member window's censuses and exits, in event order, into its summary."""

    measurement_id: str
    opened_guest_mono_ns: int
    _threads: dict[str, _ThreadState] = field(default_factory=dict)
    _cpu_ns: int = 0
    #: Some instance was read, or a complete cycle found no task at all: then zero is a measurement.
    _cpu_measured: bool = False
    _cpu_reasons: set[str] = field(default_factory=set)
    #: Exits whose CPU is still to come: only the done record that follows one carries it.
    _unaccounted: set[str] = field(default_factory=set)
    _memory_reasons: set[str] = field(default_factory=set)
    _pss_peak_bytes: int | None = None
    _valid_samples: int = 0
    _expected_samples: int = 0
    _max_gap_ms: int = 0
    _last_valid_mono_ns: int | None = None
    _last_sample_seq: int | None = None
    _observed_through_ms: int = 0

    def note_ring_loss(self, lost_events: int) -> None:
        """Record that lifecycle events were dropped, so exit records may be missing."""
        if lost_events > 0:
            self._cpu_reasons.add("ring_loss")

    def note_loss_unknown(self) -> None:
        """Record that nobody could say whether lifecycle events were dropped."""
        self._cpu_reasons.add("observer_unavailable")

    def observe_sample(self, sample: WindowSample) -> None:
        """Take one census cycle.

        An incomplete cycle moves no total: an unread counter is missing, not smaller. It still
        proves when the tasks it did read started.
        """
        if self._last_sample_seq is not None and sample.sample_seq > self._last_sample_seq + 1:
            self._cpu_reasons.add("sampling_over_budget")
            self._memory_reasons.add("sampling_over_budget")
        self._last_sample_seq = max(self._last_sample_seq or 0, sample.sample_seq)
        self._expected_samples = max(self._expected_samples, sample.sample_seq + 1)
        self._observed(sample.guest_mono_ns)
        if sample.counters & WINDOW_TRUNCATED or not sample.readings_are_complete:
            self._cpu_reasons.add("sampling_over_budget")
        for reading in sample.tasks:
            state = self._threads.setdefault(reading.instance, _ThreadState())
            state.born_in_window |= reading.born_in_window
            if not sample.readings_are_complete or state.closed:
                continue
            if reading.cpu_ns is None:
                self._cpu_reasons.add("missing_thread_baseline")
                continue
            if state.cpu_ns is None:
                # Earlier work of a task that predates the window belongs to whatever ran before.
                state.cpu_ns = 0 if reading.born_in_window else reading.cpu_ns
            self._charge(state, reading.cpu_ns)
        if sample.readings_are_complete and not sample.tasks:
            self._cpu_measured = True
        self._note_memory_cycle(sample)

    def observe_exit(self, exit_event: ThreadExit) -> None:
        """Close one task instance with the kernel's settled figure.

        A closed instance may be restated: the exit record has no CPU, and the scheduler's final
        runtime arrives with the done record, perhaps a slice later. Only its growth is charged.
        """
        state = self._threads.setdefault(exit_event.instance, _ThreadState())
        state.born_in_window |= exit_event.born_in_window
        restated, state.closed = state.closed, True
        self._observed(exit_event.guest_mono_ns)
        if exit_event.cpu_ns is None:
            if not restated:
                self._unaccounted.add(exit_event.instance)
            return
        self._unaccounted.discard(exit_event.instance)
        if state.cpu_ns is None:
            if not state.born_in_window:
                # A lifetime that may predate the window: a resident process that ran for an hour
                # and exits during this turn must not bill the hour.
                self._cpu_reasons.add("missing_thread_baseline")
                return
            state.cpu_ns = 0
        self._charge(state, exit_event.cpu_ns)

    def _charge(self, state: _ThreadState, cpu_ns: int) -> None:
        """Add one instance's growth since its last reading; a smaller value is refused."""
        previous = state.cpu_ns or 0
        if cpu_ns < previous:
            self._cpu_reasons.add("counter_regressed")
            return
        state.cpu_ns = cpu_ns
        self._cpu_ns += cpu_ns - previous
        self._cpu_measured = True

    def _observed(self, guest_mono_ns: int) -> None:
        self._observed_through_ms = max(
            self._observed_through_ms, (guest_mono_ns - self.opened_guest_mono_ns) // 1_000_000
        )

    def _note_memory_cycle(self, sample: WindowSample) -> None:
        """Let only a complete cycle set the peak: a partial sum describes other processes."""
        if sample.counters & WINDOW_PSS and not sample.counters & WINDOW_ADDRESS_SPACES_DEDUPED:
            self._memory_reasons.add("address_space_share_unverified")
        if not sample.pss_is_complete:
            self._memory_reasons.add("pss_unreadable")
            return
        self._valid_samples += 1
        self._pss_peak_bytes = max(self._pss_peak_bytes or 0, sample.pss_bytes or 0)
        if self._last_valid_mono_ns is not None:
            gap_ms = (sample.guest_mono_ns - self._last_valid_mono_ns) // 1_000_000
            self._max_gap_ms = max(self._max_gap_ms, gap_ms)
        self._last_valid_mono_ns = sample.guest_mono_ns

    def summary(
        self,
        *,
        state: str,
        duration_ms: int,
        report_seq: int,
        open_scan_ms: int = 0,
        close_scan_ms: int = 0,
    ) -> dict[str, Any]:
        """This window's reported snapshot, ``final`` or still ``collecting``."""
        observed = self._observed_through_ms
        duration = max(0, duration_ms)
        if state == "final" and observed < duration:
            # The closing census is missing. The true end and the cut-off are both kept, no metric
            # may then claim to be complete, and the state is what the request schema accepts for a
            # window prefix: it reads back as ``interrupted`` once the attempt is terminal.
            state = "collecting"
            self._cpu_reasons.add("window_prefix_retained")
            self._memory_reasons.add("window_prefix_retained")
        cpu_reasons = self._cpu_reasons | (
            {"missing_thread_baseline"} if self._unaccounted else set()
        )
        cpu_status = _metric_status(self._cpu_measured, cpu_reasons)
        return {
            "schema_version": MEMBER_WINDOW_SCHEMA_VERSION,
            "measurement_id": self.measurement_id,
            "state": state,
            "scope": MEMBER_WINDOW_SCOPE,
            "source": MEMBER_WINDOW_SOURCE,
            "report_seq": max(1, report_seq),
            "cpu": {
                "status": cpu_status,
                "method": "live_and_exit_task_counters",
                "usec": self._cpu_ns // 1_000 if self._cpu_measured else None,
                "reason_codes": sorted(cpu_reasons),
            },
            "memory": {
                "status": _metric_status(self._pss_peak_bytes is not None, self._memory_reasons),
                "method": "sampled_member_pss",
                "peak_bytes": self._pss_peak_bytes,
                "sample_interval_ms": MEMBER_WINDOW_SAMPLE_INTERVAL_MS,
                "valid_samples": self._valid_samples,
                "expected_samples": max(self._expected_samples, self._valid_samples),
                "max_gap_ms": self._max_gap_ms,
                "reason_codes": sorted(self._memory_reasons),
            },
            # Always unmeasured: task I/O accounting records whatever the filesystem chose to, so a
            # zero cannot be told from a filesystem that never charges the member.
            "storage_io": {
                "status": STATUS_UNAVAILABLE,
                "method": "task_io_accounting",
                "read_bytes": None,
                "write_bytes": None,
                "reason_codes": ["filesystem_attribution_unverified"],
            },
            "window": {
                "duration_ms": duration,
                "observed_through_ms": min(observed, duration),
                "open_scan_ms": max(0, open_scan_ms),
                "close_scan_ms": max(0, close_scan_ms),
            },
        }


def _metric_status(measured: bool, reasons: set[str]) -> str:
    if not measured:
        return STATUS_UNAVAILABLE
    return STATUS_PARTIAL if reasons else STATUS_AVAILABLE


def instance_key(*, boot_id: str, starttime_ticks: int, tid: int) -> str:
    """The stable identity of one task for one guest boot; the kernel reuses a bare TID."""
    return f"{boot_id}:{starttime_ticks}:{tid}"


def parse_window_sample(
    line: Mapping[str, Any], *, boot_id: str, opened_guest_mono_ns: int
) -> WindowSample | None:
    """Read one ``window_sample`` journal record, or None if it is not a readable one."""
    window = line.get("window")
    if line.get("kind") != "window_sample" or not isinstance(window, dict):
        return None
    counters = _int_or_none(window.get("counters"))
    sample_seq = _int_or_none(window.get("sample_seq"))
    mono_ns = _int_or_none(line.get("mono_ns"))
    if counters is None or sample_seq is None or mono_ns is None:
        return None
    return WindowSample(
        sample_seq=sample_seq,
        guest_mono_ns=mono_ns,
        counters=counters,
        tasks=tuple(
            ThreadReading(
                instance=instance_key(boot_id=boot_id, starttime_ticks=starttime, tid=tid),
                cpu_ns=_int_or_none(entry.get("cpu_ns")),
                born_in_window=starttime * NS_PER_TICK >= opened_guest_mono_ns,
            )
            for entry, tid, _tgid, starttime in _task_entries(window)
        ),
        address_spaces=_int_or_none(window.get("address_spaces")) or 0,
        pss_bytes=_int_or_none(window.get("pss_bytes")),
        pss_failed=_int_or_none(window.get("pss_failed")) or 0,
    )


def _task_entries(window: dict[str, Any]) -> Iterable[tuple[dict[str, Any], int, int, int]]:
    """Each census entry with a usable identity, and its TID, TGID and start time in ticks."""
    detail = window.get("task_detail")
    for entry in detail if isinstance(detail, list) else ():
        if not isinstance(entry, dict):
            continue
        tid, tgid = _int_or_none(entry.get("tid")), _int_or_none(entry.get("tgid"))
        starttime = _int_or_none(entry.get("starttime"))
        if tid is not None and tgid is not None and starttime is not None:
            yield entry, tid, tgid, starttime


def _journal_records(
    payload: bytes | list[dict[str, Any]],
) -> Iterable[dict[str, Any]]:
    """Each JSON object of a journal slice; a damaged line is skipped, not repaired.

    A caller with two readers for one slice decodes it once and passes them the records.
    """
    if not isinstance(payload, bytes):
        yield from payload
        return
    for raw in payload.splitlines():
        if not raw.strip():
            continue
        try:
            decoded = load_guest_json(raw)
        except ValueError:
            continue
        if isinstance(decoded, dict):
            yield decoded


def parse_window_samples(
    payload: bytes | list[dict[str, Any]],
    *,
    measurement_id: str,
    boot_id: str,
    opened_guest_mono_ns: int,
) -> list[WindowSample]:
    """Read one measurement's cycles out of a journal slice, in order.

    Cycles of another measurement on the same guest, a fork sibling's, are ignored.
    """
    samples = [
        sample
        for record in _journal_records(payload)
        if record.get("measurement_id") == measurement_id
        and (
            sample := parse_window_sample(
                record, boot_id=boot_id, opened_guest_mono_ns=opened_guest_mono_ns
            )
        )
    ]
    samples.sort(key=lambda item: item.sample_seq)
    return samples


def samples_through_closing(
    samples: Iterable[WindowSample], closing_census: int | None
) -> tuple[list[WindowSample], int | None]:
    """The cycles up to the window's closing census, and when that was taken, if it is there.

    A cycle asked for before the turn ended can be taken after the closing one: it would bill the
    finished turn for later work.
    """
    samples = list(samples)
    closed_ns = min(
        (item.guest_mono_ns for item in samples if item.sample_seq == closing_census), default=None
    )
    if closed_ns is not None:
        samples = [item for item in samples if item.guest_mono_ns <= closed_ns]
    return samples, closed_ns


@dataclass
class _Life:
    """The task a TID names now: the kernel reuses a TID the moment its owner is reaped."""

    starttime_ticks: int
    instance: str
    born: bool
    ended: bool = False


class ExitTracker:
    """Per-thread exits for one window, fed the journal one slice at a time.

    Identity is kept between slices because a census and the exit it pairs with can fall either side
    of a read boundary; a per-slice parse would name one thread twice and charge it twice.
    """

    def __init__(self, *, boot_id: str, measurement_id: str, uid: int) -> None:
        self._boot_id = boot_id
        self._measurement_id = measurement_id
        self._uid = uid
        self._lives: dict[tuple[int, int], _Life] = {}
        self._events: dict[str, ThreadExit] = {}
        #: What was last handed over per instance, so a restated exit is reported again.
        self._last_emitted: dict[str, ThreadExit] = {}
        #: Instances recorded since the last hand-over, in order; the values mean nothing.
        self._changed: dict[str, None] = {}

    def consume(self, payload: bytes | list[dict[str, Any]]) -> list[ThreadExit]:
        """Fold one slice in and return the exits it finished or restated."""
        for record in _journal_records(payload):
            self._observe(record)
        fresh: list[ThreadExit] = []
        for instance in self._changed:
            event = self._events[instance]
            if event != self._last_emitted.get(instance):
                self._last_emitted[instance] = event
                fresh.append(event)
        self._changed.clear()
        return fresh

    def _start_life(self, task: tuple[int, int], starttime_ticks: int, *, born: bool) -> _Life:
        """Begin a new life for one task number; ``born`` if this window saw it begin."""
        instance = instance_key(boot_id=self._boot_id, starttime_ticks=starttime_ticks, tid=task[0])
        self._drop_event(instance)
        life = self._lives[task] = _Life(starttime_ticks, instance, born)
        return life

    def _drop_event(self, instance: str) -> None:
        self._events.pop(instance, None)
        self._changed.pop(instance, None)

    def _observe(self, record: dict[str, Any]) -> None:
        """Fold one journal record in, or ignore it when a field is unreadable."""
        kind = record.get("kind")
        if kind == "window_sample":
            window = record.get("window")
            if record.get("measurement_id") == self._measurement_id and isinstance(window, dict):
                for _entry, thread, process, starttime in _task_entries(window):
                    self._stamp_life((thread, process), starttime)
            return
        mono_ns = _int_or_none(record.get("mono_ns"))
        tid, tgid = _int_or_none(record.get("pid")), _int_or_none(record.get("tgid"))
        if tid is None or tgid is None or mono_ns is None:
            return
        life = self._lives.get((tid, tgid))
        if kind == "fork":
            if life is None or life.ended:
                self._start_life((tid, tgid), mono_ns // NS_PER_TICK, born=True)
            else:
                life.born = True
            return
        if kind not in ("exit", "done") or _int_or_none(record.get("uid")) != self._uid:
            return
        # A done record after the exit is the scheduler's final runtime for that same life.
        if life is None or (life.ended and kind == "exit"):
            life = self._start_life((tid, tgid), mono_ns // NS_PER_TICK, born=False)
        self._record_exit(life, mono_ns, record)
        life.ended |= kind == "exit"

    def _stamp_life(self, task: tuple[int, int], starttime: int) -> None:
        """Make the kernel's start time the identity of the life a task carries."""
        life = self._lives.get(task)
        if life is not None and life.starttime_ticks == starttime:
            return
        born = False
        if life is not None and not life.ended:
            # The same life under a better stamp, so what was proved about its start still holds.
            self._drop_event(life.instance)
            self._last_emitted.pop(life.instance, None)
            born = life.born
        self._start_life(task, starttime, born=born)

    def _record_exit(self, life: _Life, mono_ns: int, record: dict[str, Any]) -> None:
        """Add one exit or done record to its instance's event."""
        accounted = (_int_or_none(record.get("counters")) or 0) & EXIT_COUNTER_CPU
        cpu_ns = _int_or_none(record.get("cpu_ns")) if accounted else None
        known = self._events.get(life.instance)
        if known is not None:
            mono_ns = max(known.guest_mono_ns, mono_ns)
            cpu_ns = known.cpu_ns if cpu_ns is None else cpu_ns
        self._events[life.instance] = ThreadExit(life.instance, mono_ns, cpu_ns, life.born)
        self._changed[life.instance] = None


def _int_or_none(value: Any) -> int | None:
    """A JSON number that is a non-negative int, or None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


#: How often a running turn may post another cumulative checkpoint, so that a crash keeps the work
#: measured up to it. A lost one is superseded by the next.
RUNNING_CHECKPOINT_INTERVAL_S = 15.0


class CheckpointSchedule:
    """Decide when a running turn may post another checkpoint: at once, then once per interval."""

    def __init__(
        self,
        *,
        interval_s: float = RUNNING_CHECKPOINT_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval_s = max(0.0, interval_s)
        self._clock = clock
        self._last_sent: float | None = None

    def due(self) -> bool:
        """Whether another checkpoint may be posted right now."""
        return self._last_sent is None or self._clock() - self._last_sent >= self._interval_s

    def mark_sent(self) -> None:
        """Record that a checkpoint was posted."""
        self._last_sent = self._clock()


#: The helper that asks the observer for a census. The observer accepts a window request only from
#: this binary, so the name is a security boundary.
MEMBER_WINDOW_DRIVER = "/usr/local/libexec/freeinference-member-window"


@dataclass(frozen=True)
class MemberWindowHandle:
    """One open member window.

    ``cursor`` is the fence taken before the opening census, so the slice read at close contains the
    baseline reading.
    """

    measurement_id: str
    uid: int
    cursor: GuestObserverCursor
    opened_host_mono: float
    open_scan_ms: int
    baseline_taken: bool = True
    #: CPU quota of this sandbox at window open.
    cpu_capacity_cores: float | None = None


class MemberWindowSampler:
    """Drive one member window through the trusted guest helper; a failed request never raises.

    The caller owns the member's turn lock, so windows for one member cannot overlap.
    """

    def __init__(
        self,
        *,
        run: Callable[[list[str], float], Any],
        interval_s: float = MEMBER_WINDOW_SAMPLE_INTERVAL_MS / 1000,
    ) -> None:
        self._run = run
        #: The planned period between censuses.
        self.interval_s = max(0.1, interval_s)

    def _request(self, *argv: str) -> bool:
        """Send one fixed request; True only when it was acknowledged."""
        # A census that outlasts its cycle would overlap the next one.
        timeout_s = max(0.5, min(2.0, self.interval_s * 2))
        try:
            return self._run([MEMBER_WINDOW_DRIVER, *argv], timeout_s).returncode == 0
        except Exception:
            return False

    def sample(self, handle: MemberWindowHandle, sample_seq: int) -> bool:
        """Take one more census. A failure is a missing cycle, not an error."""
        return self._request("sample", str(handle.uid), handle.measurement_id, str(sample_seq))

    def close(self, handle: MemberWindowHandle) -> None:
        """Stop tracking the window."""
        self._request("close", str(handle.uid), handle.measurement_id)


class WindowAccumulator:
    """One window's cumulative measurement, kept across journal reads.

    Its checkpoints come from here, and so does the final report of a turn whose journal is longer
    than one read or could not be read at its end; :func:`reduce_window` reports the others. The
    caller passes slices one at a time and in order; a snapshot may be taken meanwhile.
    """

    def __init__(
        self, *, uid: int, measurement_id: str, opened_guest_mono_ns: int, boot_id: str
    ) -> None:
        self._lock = threading.Lock()
        self._reducer = MemberWindowReducer(measurement_id, opened_guest_mono_ns)
        self._exits = ExitTracker(boot_id=boot_id, measurement_id=measurement_id, uid=uid)
        self._measurement_id = measurement_id
        self._opened_guest_mono_ns = opened_guest_mono_ns
        self._boot_id = boot_id
        #: When the guest took the window's closing census, once a slice held it.
        self.closed_guest_mono_ns: int | None = None

    def consume(self, payload: bytes, *, closing_census: int | None = None) -> int:
        """Fold one new slice in, and return how many cycles it held.

        ``closing_census`` is the number of the census that ends the window, once it has one. No
        cycle after it counts; exits do, as they settle what ran before it.
        A slice that raises is not to be passed again: it would fail again. The counters are marked
        partial for what it held.
        """
        if not payload:
            return 0
        try:
            records = list(_journal_records(payload))
            samples = parse_window_samples(
                records,
                measurement_id=self._measurement_id,
                boot_id=self._boot_id,
                opened_guest_mono_ns=self._opened_guest_mono_ns,
            )
            if self.closed_guest_mono_ns is None:
                samples, self.closed_guest_mono_ns = samples_through_closing(
                    samples, closing_census
                )
            else:
                samples = []
            exits = self._exits.consume(records)
            with self._lock:
                for sample in samples:
                    self._reducer.observe_sample(sample)
                for event in exits:
                    self._reducer.observe_exit(event)
            return len(samples)
        except Exception:
            self.note_gap()
            raise

    def note_gap(self) -> None:
        """Record that part of the journal was not folded in, so exits may be missing."""
        with self._lock:
            self._reducer.note_ring_loss(1)

    def snapshot(
        self, *, duration_ms: int, report_seq: int, open_scan_ms: int = 0
    ) -> dict[str, Any]:
        """The window's counters as they stand, with the window still open."""
        with self._lock:
            return self._reducer.summary(
                state="collecting",
                duration_ms=duration_ms,
                report_seq=report_seq,
                open_scan_ms=open_scan_ms,
            )

    def final(
        self,
        *,
        lost_events: int | None,
        duration_ms: int,
        report_seq: int,
        open_scan_ms: int,
        close_scan_ms: int,
    ) -> dict[str, Any]:
        """The closed window's report: a prefix unless what was folded reaches its end.

        ``lost_events`` is ``None`` when the observer could not say how many it dropped.
        """
        with self._lock:
            if lost_events is None:
                self._reducer.note_loss_unknown()
            else:
                self._reducer.note_ring_loss(lost_events)
            return self._reducer.summary(
                state="final",
                duration_ms=duration_ms,
                report_seq=report_seq,
                open_scan_ms=open_scan_ms,
                close_scan_ms=close_scan_ms,
            )


def reduce_window(
    *,
    uid: int,
    measurement_id: str,
    boot_id: str,
    samples: Iterable[WindowSample],
    journal_payload: bytes,
    opened_guest_mono_ns: int,
    lost_events: int,
    duration_ms: int,
    report_seq: int,
    open_scan_ms: int,
    close_scan_ms: int,
) -> dict[str, Any]:
    """Reduce one closed window into its reported snapshot: every census, then the settled exits.

    ``journal_payload`` must be the turn's whole slice; :class:`WindowAccumulator` reports a turn
    whose slice was cut.
    A shared guest has other members' processes in the same journal; only ``uid``'s are charged.
    """
    reducer = MemberWindowReducer(measurement_id, opened_guest_mono_ns)
    reducer.note_ring_loss(lost_events)
    for sample in samples:
        reducer.observe_sample(sample)
    exits = ExitTracker(boot_id=boot_id, measurement_id=measurement_id, uid=uid)
    for event in exits.consume(journal_payload):
        reducer.observe_exit(event)
    return reducer.summary(
        state="final",
        duration_ms=duration_ms,
        report_seq=report_seq,
        open_scan_ms=open_scan_ms,
        close_scan_ms=close_scan_ms,
    )
