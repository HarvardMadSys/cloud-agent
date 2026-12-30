"""Host-side contract for the trusted eBPF observer inside a Kata guest.

Docker statistics are periodic container totals: they cannot prove that a 35 ms child existed, nor
assign a shared container's totals to one member. This guest-root process records every fork, exec
and exit in the guest kernel. The agent never receives BPF capabilities: ``ChatSandboxManager``
starts the reviewed helper through a Kata-only privileged exec. No Docker call is made here.
"""

from __future__ import annotations

import contextlib
import json
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from cloud_agent_host.container.chat_sandbox_models import GUEST_OBSERVER_ROOT
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.observe.guest_observer_scripts import (
    BEGIN_SCRIPT,
    CLEANUP_SCRIPT,
    DRAIN_SCRIPT,
    SNAPSHOT_SCRIPT,
    TURN_SCRIPT,
)
from cloud_agent_host.observe.member_resources import MEMBER_WINDOW_DRIVER, parse_window_samples
from cloud_agent_host.observe.tool_windows import TOOL_MARK_HELPER, ToolMark

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable

    from cloud_agent_host.observe.tool_windows import ToolWindow
    from cloud_agent_host.observe.turn_clock import TurnClock

#: Must equal ``FI_OBSERVER_VERSION`` in ``deploy/sandbox/guest-observer.h``: the guest stamps it
#: into its status and every journal record, and both readers here refuse anything else.
GUEST_OBSERVER_VERSION = 2
GUEST_OBSERVER_SOURCE = "kata-guest-ebpf-v1"
GUEST_OBSERVER_EVENTS = f"{GUEST_OBSERVER_ROOT}/events.jsonl"
GUEST_OBSERVER_STATUS = f"{GUEST_OBSERVER_ROOT}/status.json"
GUEST_OBSERVER_BINARY = "/usr/local/libexec/freeinference-guest-observer"
#: The kernel's own boot identifier: a task's start time and TID repeat across boots.
GUEST_BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"

# One member turn may read at most this much of the group-wide journal.
MAX_OBSERVATION_BYTES = 4 * 1024 * 1024
MAX_OBSERVED_PROCESSES = 4096
MAX_OBSERVED_TOOL_MARKS = 1000
MAX_COMM_BYTES = 64
MAX_EXECUTABLE_BYTES = 512
#: A turn's census line: at most the reaper's 4,096 processes.
MAX_CENSUS_BYTES = 256 * 1024
#: How long the guest waits for a member window to open.
WINDOW_OPEN_TIMEOUT_S = 2.0

# Restart an idle observer before the helper's 64 MiB hard cap; the reserve covers ordinary activity
# while a later turn is active.
GUEST_OBSERVER_ROTATE_BYTES = 48 * 1024 * 1024


class GuestObserverProtocolError(ValueError):
    """The trusted helper returned a malformed or out-of-contract journal."""


class GuestObserverRuntimeError(RuntimeError):
    """The fixed in-guest helper could not be started, fenced, or read."""


class MemberCensusError(RuntimeError):
    """The member's processes could not be named, so no prompt may be sent."""


@dataclass(frozen=True)
class GuestObserverStatus:
    """One atomic status snapshot written after a ring-buffer drain."""

    pid: int
    poll_seq: int
    event_seq: int
    lost: int
    journal_dropped: int
    journal_bytes: int = 0
    # Of the observer's already-open fd. A PID can be reused; this pair proves that a closing fence
    # names the journal that the opening fence named.
    journal_dev: int = 0
    journal_ino: int = 0


@dataclass(frozen=True)
class GuestObserverSnapshot:
    """Status and journal position sampled against the guest monotonic clock."""

    status: GuestObserverStatus
    journal_size: int
    guest_mono_ns: int
    #: Empty unless the read was asked for it.
    guest_boot_id: str = ""


@dataclass(frozen=True)
class _BeginRead:
    """A begin's accepted opening read, then its fence and the clock bridge there.

    ``fence`` is ``None`` when it failed after the opening read was accepted, and ``problem`` says
    why.
    """

    opening: GuestObserverSnapshot
    fence: GuestObserverSnapshot | None = None
    problem: str = ""
    mono_offset_ns: int = 0
    clock_error_ns: int = 0


#: A member's processes, as (PID, start time).
MemberProcesses = tuple[tuple[int, int], ...]


@dataclass
class _TurnOpening:
    """What the turn script did beside its two reads, over every time a begin ran it."""

    uid: int
    measurement_id: str
    #: Validates the reaper's text form of a census; raises for a malformed one.
    parse_processes: Callable[[bytes], MemberProcesses]
    #: The last exec's census; ``None`` when it returned none.
    processes: MemberProcesses | None = None
    window_opened: bool = False
    window_open_ms: int = 0
    #: Whether the observer may hold the window, acknowledged or not.
    window_requested: bool = False
    #: The guest's clock as the script began and ended; 0 when it did not say.
    began_guest_ns: int = 0
    ended_guest_ns: int = 0

    def argv(self) -> tuple[str, ...]:
        """The turn script's arguments after the begin script's."""
        return (
            str(self.uid),
            MEMBER_WINDOW_DRIVER,
            self.measurement_id,
            str(WINDOW_OPEN_TIMEOUT_S),
        )

    def take(self, result: subprocess.CompletedProcess[bytes]) -> bytes:
        """Keep the census and the window's line, and return the begin script's own output."""
        census, _, rest = result.stdout.partition(b"\n")
        opening, _, rest = rest.partition(b"\n")
        fence, _, window = rest.partition(b"\n")
        self.window_opened = False
        self.began_guest_ns = self.ended_guest_ns = 0
        # The window is asked for only after the fence is printed.
        self.window_requested = self.window_requested or bool(fence)
        try:
            self._take_census(census)
        except MemberCensusError:
            # A failed exec may have ended before its census, and Docker may print in its place:
            # the caller then takes one of its own.
            if result.returncode == 0:
                raise
        if window:
            self._take_window(window)
        return opening + b"\n" + fence

    def _take_census(self, line: bytes) -> None:
        try:
            value = _small_json(line, "member process census", limit=MAX_CENSUS_BYTES)
            if "error" in value:
                raise MemberCensusError(str(value["error"])[:300])
            self.processes = self.parse_processes(value["processes"].encode("ascii"))
            self.began_guest_ns = int(value["guest_mono_ns"])
        except MemberCensusError:
            raise
        except Exception as exc:
            raise MemberCensusError(f"the census is malformed: {exc}"[:300]) from exc

    def _take_window(self, line: bytes) -> None:
        """Read whether the window opened; a line that does not say so is a window not measured."""
        with contextlib.suppress(ValueError, KeyError, TypeError):
            value = _small_json(line, "member window opening")
            ended = int(value["guest_mono_ns"])
            self.window_open_ms = max(0, (ended - int(value["started_ns"])) // 1_000_000)
            self.window_opened = value["window_opened"] is True
            self.ended_guest_ns = ended


@dataclass(frozen=True)
class GuestTurnStart:
    """What was read and opened in a member's guest before its prompt."""

    cursor: GuestObserverCursor
    #: The member's processes before the prompt; ``None``, only without a usable cursor, when the
    #: last exec returned no census.
    processes: MemberProcesses | None
    window_opened: bool = False
    #: How long the observer took to open the window.
    window_open_ms: int = 0


@dataclass(frozen=True)
class GuestObserverCursor:
    """The exact journal/loss fence captured before a member prompt is sent."""

    uid: int
    offset: int = 0
    lost: int = 0
    journal_dropped: int = 0
    poll_seq: int = 0
    observer_pid: int = 0
    event_seq: int = 0
    journal_dev: int = 0
    journal_ino: int = 0
    guest_mono_ns: int = 0
    # Added to a guest monotonic timestamp to place it on this host's monotonic axis;
    # ``clock_error_ns`` is its error bound (:func:`_clock_bridge`).
    mono_offset_ns: int = 0
    clock_error_ns: int = 0
    available: bool = False
    detail: str | None = None
    #: The guest boot this fence belongs to: a thread's identity is only unique within one.
    guest_boot_id: str = ""
    #: Set when this cursor also fences one member execution window.
    measurement_id: str | None = None

    @classmethod
    def unavailable(cls, uid: int, detail: str) -> GuestObserverCursor:
        """An explicit unavailable fence; an empty event list is not success."""
        return cls(uid=uid, detail=detail[:300])


@dataclass(frozen=True)
class GuestProcess:
    """One process identity reconstructed from loss-aware lifecycle events."""

    process_seq: int
    uid: int
    pid: int
    tgid: int
    ppid: int | None
    comm: str
    executable: str | None
    started_guest_mono_ns: int
    exited_guest_mono_ns: int | None
    started_host_mono: float
    exit_code: int | None
    observed_fork: bool
    observed_exec: bool
    observed_exit: bool
    # What the process consumed, folded from its threads' exits. Null until every counter is final
    # and for any counter this kernel does not account. CPU excludes children, which have rows of
    # their own; the peak is the group's high-water RSS.
    cpu_usec: int | None = None
    mem_peak_bytes: int | None = None
    io_read_bytes: int | None = None
    io_write_bytes: int | None = None
    io_rchar_bytes: int | None = None
    io_wchar_bytes: int | None = None

    @property
    def duration_ms(self) -> int | None:
        """Observed lifetime, or null when the process outlived the turn."""
        if self.exited_guest_mono_ns is None:
            return None
        elapsed = self.exited_guest_mono_ns - self.started_guest_mono_ns
        return max(0, round(elapsed / 1_000_000))


@dataclass(frozen=True)
class GuestObservation:
    """One member's bounded process-event window."""

    source: str | None
    complete: bool
    lost_events: int
    truncated: bool
    processes: tuple[GuestProcess, ...] = ()
    tool_marks: tuple[ToolMark, ...] = ()
    origin_guest_mono_ns: int = 0
    clock_error_ns: int = 0
    detail: str | None = None
    #: Live census cycles of the member window this slice covers.
    window_samples: tuple[Any, ...] = ()
    #: The raw journal this slice was parsed from. ``processes`` is folded per thread group; the
    #: window reducer needs the thread-level records.
    journal_payload: bytes = b""
    #: Whether ``journal_payload`` reaches the turn's end: false for a slice cut at its bound and for
    #: one that could not be read. Not ``truncated``, which damaged and dropped lines also set.
    slice_whole: bool = True
    #: Where the journal ended at the drain's flush, which is the turn's end; ``None`` if the drain
    #: failed.
    journal_end: int | None = None

    @classmethod
    def unavailable(cls, detail: str | None) -> GuestObservation:
        """Return no rows while preserving why zero rows prove nothing."""
        return cls(
            source=None,
            complete=False,
            lost_events=0,
            truncated=False,
            detail=(detail or "guest observer unavailable")[:300],
            slice_whole=False,
        )


class GuestObserverController:
    """Drive one trusted observer through a container-specific exec transport.

    Docker identity checks stay with the caller: this class receives two fixed exec seams and never
    accepts an argv from a job. A caller that may start or restart the helper holds the container's
    observer lock.
    """

    def __init__(
        self,
        *,
        capture: Callable[[list[str], float], subprocess.CompletedProcess[bytes]],
        privileged: Callable[[list[str], bool, float], subprocess.CompletedProcess[str]],
    ) -> None:
        self._capture = capture
        self._privileged = privileged

    def snapshot(self, *, wait_s: float = 3.0) -> GuestObserverSnapshot:
        """Read one atomic status/size/guest-clock tuple from the root journal."""
        result = self._capture(
            _script_argv(SNAPSHOT_SCRIPT, str(wait_s)),
            max(5.0, wait_s + 2.0),
        )
        if result.returncode != 0:
            raise GuestObserverRuntimeError(
                "guest observer snapshot failed: " + _stderr_tail(result)
            )
        try:
            return parse_snapshot(result.stdout)
        except GuestObserverProtocolError as exc:
            raise GuestObserverRuntimeError(str(exc)) from exc

    def _opening(self, *, idle: bool, turn: _TurnOpening | None = None) -> _BeginRead:
        """Read the opening fence and the fence after it, starting the helper if it is missing.

        A cursor already open on the guest forbids a restart, so that caller waits instead.
        """
        if idle:
            try:
                return self._begin_read(opening_wait_s=0, turn=turn)
            except GuestObserverRuntimeError:
                self.ensure()
        return self._begin_read(opening_wait_s=3.0, turn=turn)

    def _begin_read(self, *, opening_wait_s: float, turn: _TurnOpening | None) -> _BeginRead:
        """Run the fixed begin script: the opening read, a full poll, then the fence.

        The opening read checks liveness and the trusted binary. It may come from a poll that
        started before it, so the fence crosses the following complete poll too: pre-turn events and
        losses are then the baseline's. Only a failed opening read raises, which a restart answers;
        a failed fence comes back as a read without one.

        For a ``turn`` the same exec first names the member's processes, and last opens its window.
        """
        # Both waits, plus the two seconds a single read is allowed.
        timeout_s = opening_wait_s + 3.0 + 2.0
        script, extra = BEGIN_SCRIPT, tuple[str, ...]()
        if turn is not None:
            script, extra = TURN_SCRIPT, turn.argv()
            # An earlier exec's census is stale once this one is needed.
            turn.processes = None
            timeout_s += WINDOW_OPEN_TIMEOUT_S
        argv = _script_argv(script, str(opening_wait_s), "3.0", GUEST_BOOT_ID_PATH, *extra)
        host_before = time.monotonic_ns()
        try:
            result = self._capture(argv, timeout_s)
        except Exception:
            if turn is not None:
                # It may have been cut off after its window opened.
                turn.window_requested = True
            raise
        host_after = time.monotonic_ns()
        failed, stderr = result.returncode != 0, _stderr_tail(result)
        output = result.stdout if turn is None else turn.take(result)
        opening_line, _, fence_line = output.partition(b"\n")
        try:
            opening = parse_snapshot(opening_line)
        except GuestObserverProtocolError as exc:
            detail = stderr if failed else str(exc)
            raise GuestObserverRuntimeError("guest observer snapshot failed: " + detail) from exc
        if failed:
            return _BeginRead(opening, problem="guest observer fence failed: " + stderr)
        try:
            fence = parse_snapshot(fence_line)
        except GuestObserverProtocolError as exc:
            return _BeginRead(opening, problem=str(exc))
        if (
            fence.status.pid != opening.status.pid
            or fence.status.poll_seq <= opening.status.poll_seq + 1
        ):
            return _BeginRead(opening, problem="guest observer fence did not cross a full poll")
        began_ns = (turn.began_guest_ns if turn is not None else 0) or opening.guest_mono_ns
        ended_ns = (turn.ended_guest_ns if turn is not None else 0) or fence.guest_mono_ns
        offset, error = _clock_bridge(
            host_before, host_after, began_ns, fence.guest_mono_ns, ended_ns
        )
        return _BeginRead(opening, fence, mono_offset_ns=offset, clock_error_ns=error)

    def ensure(self) -> None:
        """Start the reviewed eBPF helper, unless it answers already."""
        try:
            self.snapshot(wait_s=0)
        except GuestObserverRuntimeError:
            self.start()

    def start(self) -> None:
        """Replace one stale singleton and wait until every probe is attached."""
        cleaned = self._privileged(_script_argv(CLEANUP_SCRIPT), False, 30.0)
        if cleaned.returncode != 0:
            raise GuestObserverRuntimeError(
                "stale guest observer cleanup failed: " + _stderr_tail(cleaned)
            )
        started = self._privileged([GUEST_OBSERVER_BINARY], True, 30.0)
        if started.returncode != 0:
            raise GuestObserverRuntimeError(
                "guest observer could not start: " + _stderr_tail(started)
            )
        deadline = time.monotonic() + 5.0
        problem = "guest observer did not become ready"
        while time.monotonic() < deadline:
            try:
                self.snapshot()
                return
            except GuestObserverRuntimeError as exc:
                problem = str(exc)
                time.sleep(0.05)
        raise GuestObserverRuntimeError(problem)

    def begin(
        self, *, user_uid: int, idle: bool = True, measurement_id: str | None = None
    ) -> GuestObserverCursor:
        """Fence the journal immediately before one prompt is admitted.

        ``idle`` says that no cursor is open on this guest: only then may a missing helper be
        started, or one whose journal has grown too long be replaced, since either invalidates every
        older cursor.
        """
        return self._begin(user_uid=user_uid, idle=idle, measurement_id=measurement_id)

    def begin_turn(
        self,
        *,
        user_uid: int,
        idle: bool,
        measurement_id: str,
        parse_processes: Callable[[bytes], MemberProcesses],
    ) -> GuestTurnStart:
        """Name the member's processes, fence the journal and open the member's window.

        One exec while the helper answers, in that order inside the guest (:data:`TURN_SCRIPT`), so
        the window never opens before its fence. A census the guest could not take raises
        :class:`MemberCensusError`. No window outlives a begin that returns no usable cursor.
        """
        turn = _TurnOpening(user_uid, measurement_id, parse_processes)
        cursor: GuestObserverCursor | None = None
        try:
            cursor = self._begin(
                user_uid=user_uid, idle=idle, measurement_id=measurement_id, turn=turn
            )
        finally:
            if turn.window_requested and (cursor is None or not cursor.available):
                with contextlib.suppress(Exception):
                    self._capture(
                        [MEMBER_WINDOW_DRIVER, "close", str(user_uid), measurement_id],
                        WINDOW_OPEN_TIMEOUT_S,
                    )
        return GuestTurnStart(
            cursor=cursor,
            processes=turn.processes,
            window_opened=cursor.available and turn.window_opened,
            window_open_ms=turn.window_open_ms,
        )

    def _begin(
        self,
        *,
        user_uid: int,
        idle: bool,
        measurement_id: str | None,
        turn: _TurnOpening | None = None,
    ) -> GuestObserverCursor:
        try:
            read = self._opening(idle=idle, turn=turn)
            if idle and read.opening.journal_size >= GUEST_OBSERVER_ROTATE_BYTES:
                # Decided before the fence is acted on: nothing else replaces a helper that answers
                # but has stopped publishing. A failed replacement must not reject the turn.
                with contextlib.suppress(Exception):
                    self.start()
                read = self._opening(idle=True, turn=turn)
        except MemberCensusError:
            raise
        except Exception as exc:
            return GuestObserverCursor.unavailable(user_uid, str(exc))
        snapshot = read.fence
        if snapshot is None:
            return GuestObserverCursor.unavailable(user_uid, read.problem)
        return GuestObserverCursor(
            uid=user_uid,
            offset=snapshot.journal_size,
            lost=snapshot.status.lost,
            journal_dropped=snapshot.status.journal_dropped,
            poll_seq=snapshot.status.poll_seq,
            observer_pid=snapshot.status.pid,
            event_seq=snapshot.status.event_seq,
            journal_dev=snapshot.status.journal_dev,
            journal_ino=snapshot.status.journal_ino,
            guest_mono_ns=snapshot.guest_mono_ns,
            mono_offset_ns=read.mono_offset_ns,
            clock_error_ns=read.clock_error_ns,
            available=True,
            guest_boot_id=read.opening.guest_boot_id,
            measurement_id=measurement_id,
        )

    def finish(self, cursor: GuestObserverCursor | None) -> GuestObservation:
        """Drain and read exactly one cursor's bounded event slice.

        A slice read alongside a reset fence is discarded unparsed.
        """
        if cursor is None:
            return GuestObservation.unavailable("turn had no guest observer cursor")
        if not cursor.available:
            return GuestObservation.unavailable(cursor.detail)
        try:
            closing, snapshot, payload = self._drain(cursor)
            problem = _drain_problem(cursor, closing, snapshot)
            if problem is not None:
                return GuestObservation.unavailable(problem)
            available = snapshot.journal_size - cursor.offset
            count = min(available, MAX_OBSERVATION_BYTES)
            if len(payload) != count:
                raise GuestObserverRuntimeError(
                    "guest observer journal read stopped before its published fence"
                )
            return finish_observation(
                cursor=cursor,
                snapshot=snapshot,
                payload=payload,
                truncated=available > count,
            )
        except Exception as exc:
            return GuestObservation.unavailable(str(exc))

    def _drain(
        self, cursor: GuestObserverCursor
    ) -> tuple[GuestObserverSnapshot, GuestObserverSnapshot, bytes]:
        """Run the fixed drain script for one cursor's fence."""
        result = self._capture(
            _script_argv(
                DRAIN_SCRIPT,
                str(cursor.offset),
                str(cursor.journal_dev),
                str(cursor.journal_ino),
                str(MAX_OBSERVATION_BYTES),
                "3.0",
            ),
            # Both publication waits, plus ten seconds for the journal read.
            2 * 3.0 + 10.0,
        )
        if result.returncode != 0:
            raise GuestObserverRuntimeError(
                "guest observer journal drain failed: " + _stderr_tail(result)
            )
        try:
            return parse_drain(result.stdout)
        except GuestObserverProtocolError as exc:
            raise GuestObserverRuntimeError(str(exc)) from exc


def _script_argv(script: str, *args: str) -> list[str]:
    """One fixed observer script, given the observer's own paths and then ``args``."""
    paths = (GUEST_OBSERVER_STATUS, GUEST_OBSERVER_EVENTS, GUEST_OBSERVER_BINARY)
    return ["python3", "-I", "-c", script, *paths, *args]


def _stderr_tail(result: subprocess.CompletedProcess[Any]) -> str:
    stderr = result.stderr
    return (stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else stderr)[-300:]


@dataclass
class _MutableProcess:
    process_seq: int
    uid: int
    pid: int
    tgid: int
    ppid: int | None
    comm: str
    executable: str | None
    started_ns: int
    exited_ns: int | None = None
    exit_code: int | None = None
    observed_fork: bool = False
    observed_exec: bool = False
    # The group's live count reached zero. A leader may exit while its threads live on, so only this
    # is the process's end.
    dead_seen: bool = False
    # Tasks whose exit was seen but whose final deschedule (``done``) was not.
    pending_done: set[int] = field(default_factory=set)
    cpu_ns: int | None = None
    mem_peak_bytes: int | None = None
    io_read_bytes: int | None = None
    io_write_bytes: int | None = None
    io_rchar_bytes: int | None = None
    io_wchar_bytes: int | None = None

    @property
    def settled(self) -> bool:
        """Whether every counter this group will ever report has arrived."""
        return self.dead_seen and not self.pending_done

    def absorb(self, counters: dict[str, int]) -> None:
        """Fold one task's counters into its thread group.

        Sums for time and bytes, since each task reports only its own share; a maximum for the peak,
        which the kernel settles once.
        """
        for name in (
            "cpu_ns",
            "io_read_bytes",
            "io_write_bytes",
            "io_rchar_bytes",
            "io_wchar_bytes",
        ):
            value = counters.get(name)
            if value is not None:
                setattr(self, name, (getattr(self, name) or 0) + value)
        peak = counters.get("mem_peak_bytes")
        if peak is not None:
            self.mem_peak_bytes = max(self.mem_peak_bytes or 0, peak)


# Bits of the journal's ``counters`` field, matching ``fi_process_counter``.
_COUNTER_CPU = 1
_COUNTER_MAXRSS = 2
_COUNTER_IO = 4
_COUNTER_XACCT = 8
_COUNTER_GROUP = 16


def _counter_bits(event: dict[str, Any]) -> int:
    raw_bits = event.get("counters", 0)
    if isinstance(raw_bits, bool) or not isinstance(raw_bits, int) or raw_bits < 0:
        raise GuestObserverProtocolError("guest process exit counters flag is malformed")
    return raw_bits


def _exit_counters(event: dict[str, Any]) -> dict[str, int]:
    """The accounting one task's record carries, keyed by our names.

    A clear bit is an absent key, never a zero. CPU comes only from ``done`` records: the tick-based
    time of an exit record reads zero for most sub-millisecond processes.
    """
    raw_bits = _counter_bits(event)
    counters: dict[str, int] = {}
    if raw_bits & _COUNTER_CPU and event.get("kind") == "done":
        counters["cpu_ns"] = _integer(event, "cpu_ns")
    if raw_bits & _COUNTER_MAXRSS:
        counters["mem_peak_bytes"] = _integer(event, "maxrss_bytes")
    if raw_bits & _COUNTER_IO:
        counters["io_read_bytes"] = _integer(event, "read_bytes")
        counters["io_write_bytes"] = _integer(event, "write_bytes")
    if raw_bits & _COUNTER_XACCT:
        counters["io_rchar_bytes"] = _integer(event, "rchar")
        counters["io_wchar_bytes"] = _integer(event, "wchar")
    return counters


def _group_dead(event: dict[str, Any]) -> bool:
    """Whether this exit emptied its thread group, per the kernel's live count.

    Without that count the group is never closed, and reports no consumption rather than a guess.
    """
    if not _counter_bits(event) & _COUNTER_GROUP:
        return False
    value = event.get("group_dead")
    if not isinstance(value, bool):
        raise GuestObserverProtocolError("guest process group-exit flag is malformed")
    return value


def _bounded_text(value: Any, limit: int) -> str:
    """A single-line UTF-8-ish field bounded for storage and UI."""
    if not isinstance(value, str):
        return ""
    return value.replace("\x00", "").replace("\n", " ").replace("\r", " ")[:limit]


def parse_status(value: Any) -> GuestObserverStatus:
    """Validate the observer-owned status object without truthy coercions."""
    if not isinstance(value, dict):
        raise GuestObserverProtocolError("guest observer status is not an object")
    if value.get("version") != GUEST_OBSERVER_VERSION or value.get("ready") is not True:
        raise GuestObserverProtocolError("guest observer is not ready at the expected version")

    def integer(name: str, *, positive: bool = False) -> int:
        item = value.get(name)
        if isinstance(item, bool) or not isinstance(item, int):
            raise GuestObserverProtocolError(f"guest observer {name} is not an integer")
        floor = 1 if positive else 0
        if item < floor:
            raise GuestObserverProtocolError(f"guest observer {name} is outside its range")
        return item

    return GuestObserverStatus(
        pid=integer("pid", positive=True),
        poll_seq=integer("poll_seq"),
        event_seq=integer("event_seq"),
        lost=integer("lost"),
        journal_dropped=integer("journal_dropped"),
        journal_bytes=integer("journal_bytes"),
        journal_dev=integer("journal_dev"),
        journal_ino=integer("journal_ino", positive=True),
    )


def _small_json(payload: bytes, what: str, *, limit: int = 64 * 1024) -> Any:
    """Decode one bounded JSON document the fixed guest scripts printed."""
    if len(payload) > limit:
        raise GuestObserverProtocolError(f"{what} is too large")
    try:
        return load_guest_json(payload)
    except ValueError as exc:
        raise GuestObserverProtocolError(f"{what} is not JSON") from exc


def _snapshot_value(value: Any) -> GuestObserverSnapshot:
    """Validate one decoded status/size/guest-clock publication."""
    if not isinstance(value, dict):
        raise GuestObserverProtocolError("guest observer snapshot is not an object")
    size = value.get("journal_size")
    mono = value.get("guest_mono_ns")
    if (
        isinstance(size, bool)
        or not isinstance(size, int)
        or size < 0
        or isinstance(mono, bool)
        or not isinstance(mono, int)
        or mono <= 0
    ):
        raise GuestObserverProtocolError("guest observer snapshot counters are malformed")
    status = parse_status(value.get("status"))
    if size != status.journal_bytes:
        raise GuestObserverProtocolError("guest observer journal fence is inconsistent")
    boot_id = value.get("boot_id", "")
    if not isinstance(boot_id, str):
        raise GuestObserverProtocolError("guest observer boot identifier is not text")
    return GuestObserverSnapshot(
        status=status,
        journal_size=size,
        guest_mono_ns=mono,
        guest_boot_id=boot_id.strip()[:64],
    )


def parse_snapshot(payload: bytes) -> GuestObserverSnapshot:
    """Parse one JSON snapshot emitted by the fixed in-guest probe command."""
    return _snapshot_value(_small_json(payload, "guest observer snapshot"))


def parse_drain(payload: bytes) -> tuple[GuestObserverSnapshot, GuestObserverSnapshot, bytes]:
    """Split the drain script's output into its closing and flushed publications and the slice."""
    header, newline, journal = payload.partition(b"\n")
    if not newline:
        raise GuestObserverProtocolError("guest observer drain has no status line")
    value = _small_json(header, "guest observer drain status")
    if not isinstance(value, dict):
        raise GuestObserverProtocolError("guest observer drain status is not an object")
    return _snapshot_value(value.get("closing")), _snapshot_value(value.get("flushed")), journal


def _clock_bridge(
    host_before: int, host_after: int, began_ns: int, fence_ns: int, ended_ns: int
) -> tuple[int, int]:
    """The offset from the guest clock to the host's at the fence, and its error.

    The guest read its clock early in the exec, at the fence and at its last step, and the host
    timed that exec, so the fence was read no sooner than the first span after the exec began and
    no later than the second one before its return. The error is half of what is left. Spans that
    do not fit the round trip mean the clocks disagree, and only the whole exec brackets the fence.
    """
    before, after = fence_ns - began_ns, ended_ns - fence_ns
    if before < 0 or after < 0 or before + after > host_after - host_before:
        before = after = 0
    earliest = host_before + before
    width = host_after - after - earliest
    # Rounded up, so an odd width's far end is still inside the bound.
    return earliest + width // 2 - fence_ns, (width + 1) // 2


def _drain_problem(
    cursor: GuestObserverCursor,
    closing: GuestObserverSnapshot,
    flushed: GuestObserverSnapshot,
) -> str | None:
    """Why a drain's two publications cannot close this cursor, or None.

    The closing one must continue the cursor's fence and the flushed one the closing one: the same
    process, the same journal file, no counter gone backwards, and a full poll between them.
    """
    if closing.status.pid != cursor.observer_pid:
        return "guest observer restarted mid-turn"
    if (
        closing.status.journal_dev != cursor.journal_dev
        or closing.status.journal_ino != cursor.journal_ino
    ):
        return "guest observer journal changed mid-turn"
    if closing.status.event_seq < cursor.event_seq:
        return "guest observer event sequence reset mid-turn"
    if closing.status.lost < cursor.lost or closing.status.journal_dropped < cursor.journal_dropped:
        return "guest observer loss counters reset mid-turn"
    if flushed.status.pid != cursor.observer_pid:
        return "guest observer restarted while flushing"
    if (
        flushed.status.journal_dev != cursor.journal_dev
        or flushed.status.journal_ino != cursor.journal_ino
    ):
        return "guest observer journal changed while flushing"
    if flushed.status.poll_seq <= closing.status.poll_seq + 1:
        return "guest observer did not publish a full poll after the turn"
    if flushed.status.event_seq < closing.status.event_seq:
        return "guest observer event sequence reset while flushing"
    if (
        flushed.status.lost < closing.status.lost
        or flushed.status.journal_dropped < closing.status.journal_dropped
    ):
        return "guest observer loss counters reset while flushing"
    if flushed.journal_size < cursor.offset:
        return "guest observer journal restarted mid-turn"
    return None


def _integer(event: dict[str, Any], name: str, *, positive: bool = False) -> int:
    value = event.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise GuestObserverProtocolError(f"guest process event {name} is not an integer")
    if value < (1 if positive else 0):
        raise GuestObserverProtocolError(f"guest process event {name} is outside its range")
    return value


def _decoded_exit_code(raw: int) -> int:
    """Turn Linux's wait status into the shell-style code an owner recognizes."""
    signal = raw & 0x7F
    if signal:
        return 128 + signal
    return (raw >> 8) & 0xFF


def _finish_process(item: _MutableProcess, cursor: GuestObserverCursor) -> GuestProcess:
    offset = cursor.mono_offset_ns
    # Before the group is settled, a partial thread sum would read as the whole.
    settled = item.settled
    return GuestProcess(
        process_seq=item.process_seq,
        uid=item.uid,
        pid=item.pid,
        tgid=item.tgid,
        ppid=item.ppid,
        comm=item.comm,
        executable=item.executable,
        started_guest_mono_ns=item.started_ns,
        exited_guest_mono_ns=item.exited_ns,
        started_host_mono=(item.started_ns + offset) / 1_000_000_000,
        exit_code=item.exit_code,
        observed_fork=item.observed_fork,
        observed_exec=item.observed_exec,
        observed_exit=item.dead_seen,
        cpu_usec=(item.cpu_ns // 1000 if settled and item.cpu_ns is not None else None),
        mem_peak_bytes=item.mem_peak_bytes if settled else None,
        io_read_bytes=item.io_read_bytes if settled else None,
        io_write_bytes=item.io_write_bytes if settled else None,
        io_rchar_bytes=item.io_rchar_bytes if settled else None,
        io_wchar_bytes=item.io_wchar_bytes if settled else None,
    )


def _task_ids(event: dict[str, Any]) -> tuple[int, int, int]:
    """The task's pid, its thread group's id, and its parent pid (0 when unknown)."""
    return (
        _integer(event, "pid", positive=True),
        _integer(event, "tgid", positive=True),
        _integer(event, "ppid"),
    )


def _names(event: dict[str, Any]) -> tuple[str, str | None]:
    """The command name and the executable a leader's record carries, bounded."""
    comm = _bounded_text(event.get("comm"), MAX_COMM_BYTES) or "process"
    executable = _bounded_text(event.get("filename"), MAX_EXECUTABLE_BYTES) or None
    return comm, executable


class _Journal:
    """The processes and tool marks of one UID, rebuilt from one journal slice."""

    def __init__(self, cursor: GuestObserverCursor) -> None:
        self.cursor = cursor
        self.malformed = False
        self.active: dict[int, _MutableProcess] = {}
        self.finished: list[_MutableProcess] = []
        # Every group this slice created, live or exited, by leader pid: a thread can exit after its
        # leader's record was closed, and its CPU still belongs to that row.
        self.by_tgid: dict[int, _MutableProcess] = {}
        self.tool_marks: list[ToolMark] = []
        self.next_process_seq = 1
        # Re-reading an event from at or before the cursor means the byte and event fences
        # disagreed; the result is then partial rather than double-charged.
        self.previous_event_seq = cursor.event_seq

    @property
    def processes(self) -> int:
        """How many process rows the slice has produced so far."""
        return len(self.finished) + len(self.active)

    def read(self, raw_line: bytes) -> None:
        """Apply one event line, raising if it is malformed."""
        event = json.loads(raw_line)
        if not isinstance(event, dict):
            raise GuestObserverProtocolError("guest process event is not an object")
        version = _integer(event, "version", positive=True)
        if version != GUEST_OBSERVER_VERSION:
            raise GuestObserverProtocolError("guest process event version changed")
        event_seq = _integer(event, "seq", positive=True)
        if event_seq <= self.previous_event_seq:
            raise GuestObserverProtocolError("guest process event sequence went backwards")
        self.previous_event_seq = event_seq
        if _integer(event, "uid") != self.cursor.uid:
            return
        kind: Any = event.get("kind")
        if kind == "window_sample":
            return
        handler = self._HANDLERS.get(kind)
        if handler is None:
            raise GuestObserverProtocolError("guest process event kind is unknown")
        mono_ns = _integer(event, "mono_ns", positive=True)
        # An event timestamped before the opening snapshot can reach the journal after its byte
        # fence; the guest clock is the authoritative lower bound.
        if mono_ns <= self.cursor.guest_mono_ns:
            return
        handler(self, event, mono_ns)

    def result(self) -> tuple[tuple[GuestProcess, ...], tuple[ToolMark, ...], bool]:
        """The slice's processes, oldest first and capped, its tool marks, and the malformed flag."""
        finished = [*self.finished, *self.active.values()]
        finished.sort(key=lambda item: (item.started_ns, item.process_seq))
        bounded = finished[:MAX_OBSERVED_PROCESSES]
        return (
            tuple(_finish_process(item, self.cursor) for item in bounded),
            tuple(self.tool_marks),
            self.malformed or len(finished) > len(bounded),
        )

    def _tool_mark(self, event: dict[str, Any], mono_ns: int) -> None:
        tool_use_id = event.get("tool_use_id")
        if (
            not isinstance(tool_use_id, str)
            or not tool_use_id
            or len(tool_use_id) > 200
            or any(
                not (character.isascii() and (character.isalnum() or character in "_-"))
                for character in tool_use_id
            )
        ):
            raise GuestObserverProtocolError("guest tool mark id is malformed")
        _integer(event, "pid", positive=True)
        if len(self.tool_marks) >= MAX_OBSERVED_TOOL_MARKS:
            # A same-UID caller can exhaust this cap, which must not make the process census
            # incomplete; calls without a pair keep message-level timing.
            return
        self.tool_marks.append(
            ToolMark(
                host_mono=(mono_ns + self.cursor.mono_offset_ns) / 1_000_000_000,
                phase="pre" if event["kind"] == "tool_pre" else "post",
                tool_use_id=tool_use_id,
                guest_mono_ns=mono_ns,
            )
        )

    def _done(self, event: dict[str, Any], mono_ns: int) -> None:
        # The task left the CPU for the last time and its scheduler runtime is final.
        pid, tgid, _ = _task_ids(event)
        group = self.by_tgid.get(tgid)
        if group is not None:
            group.absorb(_exit_counters(event))
            group.pending_done.discard(pid)

    def _fork(self, event: dict[str, Any], mono_ns: int) -> None:
        pid, tgid, ppid = _task_ids(event)
        if pid != tgid:
            # A thread; only leaders have rows.
            return
        current = self.active.get(pid)
        if current is not None:
            # PID reuse without the previous exit: the journal has a gap. Keep both.
            self.finished.append(current)
            self.malformed = True
        self._start(pid, ppid, *_names(event), mono_ns, observed_fork=True)

    def _exec(self, event: dict[str, Any], mono_ns: int) -> None:
        pid, tgid, ppid = _task_ids(event)
        if pid != tgid:
            return
        comm, executable = _names(event)
        current = self.active.get(pid)
        if current is None:
            # The observer may have started between fork and exec.
            current = self._start(pid, ppid, comm, executable, mono_ns, observed_fork=False)
        current.observed_exec = True
        current.comm = comm
        current.executable = executable or current.executable
        current.ppid = ppid or current.ppid

    def _exit(self, event: dict[str, Any], mono_ns: int) -> None:
        pid, tgid, _ = _task_ids(event)
        if pid != tgid:
            # A thread's exit carries its own share of the group's I/O, and may empty the group.
            group = self.by_tgid.get(tgid)
            if group is not None:
                group.absorb(_exit_counters(event))
                group.pending_done.add(pid)
                if _group_dead(event):
                    self._close(group, mono_ns)
            return
        current = self.active.get(pid)
        if current is None:
            # A baseline process, normally the resident CLI, not one this turn created.
            return
        comm, _ = _names(event)
        raw_exit = event.get("exit_code")
        if isinstance(raw_exit, bool) or not isinstance(raw_exit, int):
            raise GuestObserverProtocolError("guest process exit status is not an integer")
        # Counters before the lifecycle flags: a malformed counter leaves the row unexited.
        counters = _exit_counters(event)
        group_dead = _group_dead(event)
        current.absorb(counters)
        current.pending_done.add(pid)
        current.exit_code = _decoded_exit_code(raw_exit)
        current.comm = comm or current.comm
        # A leader whose threads live on has not ended the process.
        if group_dead:
            self._close(current, mono_ns)

    def _start(
        self,
        pid: int,
        ppid: int,
        comm: str,
        executable: str | None,
        mono_ns: int,
        *,
        observed_fork: bool,
    ) -> _MutableProcess:
        """Open a row for the leader ``pid``."""
        process = _MutableProcess(
            process_seq=self.next_process_seq,
            uid=self.cursor.uid,
            pid=pid,
            tgid=pid,
            ppid=ppid or None,
            comm=comm,
            executable=executable,
            started_ns=mono_ns,
            observed_fork=observed_fork,
        )
        self.next_process_seq += 1
        self.active[pid] = process
        self.by_tgid[pid] = process
        return process

    def _close(self, group: _MutableProcess, mono_ns: int) -> None:
        """The thread group is dead: the process's lifetime ends here."""
        if group.dead_seen:
            return
        group.dead_seen = True
        group.exited_ns = mono_ns
        if self.active.get(group.pid) is group:
            self.active.pop(group.pid)
            self.finished.append(group)

    _HANDLERS: ClassVar[dict[str, Callable[[_Journal, dict[str, Any], int], None]]] = {
        "fork": _fork,
        "exec": _exec,
        "exit": _exit,
        "done": _done,
        "tool_pre": _tool_mark,
        "tool_post": _tool_mark,
    }


def parse_events(
    payload: bytes,
    *,
    cursor: GuestObserverCursor,
) -> tuple[tuple[GuestProcess, ...], tuple[ToolMark, ...], bool]:
    """Reconstruct every process of ``cursor.uid`` from one journal slice.

    The returned flag is true when input was malformed or exceeded the process cap, which makes the
    observation incomplete.
    """
    if not cursor.available:
        return (), (), False
    journal = _Journal(cursor)
    if payload and not payload.endswith(b"\n"):
        # A snapshot may catch the observer mid-write; the partial tail is ignored.
        payload, _, _tail = payload.rpartition(b"\n")
        payload += b"\n" if payload else b""
        journal.malformed = True
    for raw_line in payload.splitlines():
        # A member window census is not a process event, and has its own line bound. Tested on the
        # raw bytes, so one is never handed to the process parser.
        if not raw_line or b'"kind":"window_sample"' in raw_line:
            continue
        if len(raw_line) > 4096:
            journal.malformed = True
            continue
        try:
            journal.read(raw_line)
        except (GuestObserverProtocolError, UnicodeDecodeError, json.JSONDecodeError):
            journal.malformed = True
            continue
        if journal.processes > MAX_OBSERVED_PROCESSES:
            journal.malformed = True
            break
    return journal.result()


def finish_observation(
    *,
    cursor: GuestObserverCursor,
    snapshot: GuestObserverSnapshot,
    payload: bytes,
    truncated: bool,
) -> GuestObservation:
    """Close an available cursor on the slice read for it, ``truncated`` if cut at its bound."""
    lost = max(0, snapshot.status.lost - cursor.lost)
    journal_dropped = max(0, snapshot.status.journal_dropped - cursor.journal_dropped)
    processes, tool_marks, malformed = parse_events(payload, cursor=cursor)
    was_truncated = truncated or journal_dropped > 0 or malformed
    window_samples = tuple(
        parse_window_samples(
            payload,
            measurement_id=cursor.measurement_id,
            boot_id=cursor.guest_boot_id,
            # The window opens on this same fence, so this is the origin a task's start time is
            # compared against.
            opened_guest_mono_ns=cursor.guest_mono_ns,
        )
        if cursor.measurement_id
        else ()
    )
    return GuestObservation(
        source=GUEST_OBSERVER_SOURCE,
        complete=lost == 0 and not was_truncated,
        lost_events=lost + journal_dropped,
        truncated=was_truncated,
        processes=processes,
        tool_marks=tool_marks,
        origin_guest_mono_ns=cursor.guest_mono_ns,
        clock_error_ns=cursor.clock_error_ns,
        window_samples=window_samples,
        journal_payload=payload,
        slice_whole=not truncated,
        journal_end=snapshot.journal_size,
    )


def attribute_processes(
    observation: GuestObservation,
    windows: list[ToolWindow],
    *,
    clock: TurnClock,
    windows_complete: bool = True,
) -> tuple[list[dict[str, Any]], dict[int, int]]:
    """Map observed process starts to every plausible tool window.

    Where windows overlap, every call sequence number is kept. If any window was dropped, no
    retained one may claim a process: the missing call could have overlapped each of them.
    """
    error_s = observation.clock_error_ns / 1_000_000_000
    counts = dict.fromkeys(range(1, len(windows) + 1), 0)
    rows: list[dict[str, Any]] = []
    ordered = sorted(observation.processes, key=lambda item: item.process_seq)
    for process in ordered:
        # A boundary hook is instrumentation: its row stays, but it is not charged to a tool.
        platform_process = process.executable == TOOL_MARK_HELPER
        call_seqs: list[int] = []
        if not platform_process and windows_complete:
            for index, window in enumerate(windows, start=1):
                if not _started_inside(process, window, error_s):
                    continue
                call_seqs.append(index)
                counts[index] += 1
        rows.append(
            {
                "process_seq": process.process_seq,
                "uid": process.uid,
                "pid": process.pid,
                "tgid": process.tgid,
                "ppid": process.ppid,
                "comm": process.comm,
                "executable": process.executable,
                "started_at": clock.utc(process.started_host_mono),
                "started_offset_ms": max(
                    0,
                    round(
                        (process.started_guest_mono_ns - observation.origin_guest_mono_ns)
                        / 1_000_000
                    ),
                ),
                "duration_ms": process.duration_ms,
                "exit_code": process.exit_code,
                "observed_fork": process.observed_fork,
                "observed_exec": process.observed_exec,
                "observed_exit": process.observed_exit,
                "tool_call_seqs": call_seqs,
                "cpu_usec": process.cpu_usec,
                "mem_peak_bytes": process.mem_peak_bytes,
                "io_read_bytes": process.io_read_bytes,
                "io_write_bytes": process.io_write_bytes,
                "io_rchar_bytes": process.io_rchar_bytes,
                "io_wchar_bytes": process.io_wchar_bytes,
            }
        )
    return rows, counts


def _started_inside(process: GuestProcess, window: ToolWindow, error_s: float) -> bool:
    """Whether the process began inside the window, on the clock the window is on.

    A window the guest's own hooks bounded shares the process journal's clock. A message-level
    window is on the host's clock, so it is widened by the bridge's measured error.
    """
    if window.opened_guest_ns is not None and window.closed_guest_ns is not None:
        return window.opened_guest_ns <= process.started_guest_mono_ns <= window.closed_guest_ns
    if process.started_host_mono + error_s < window.opened_mono:
        return False
    end = window.closed_mono
    return end is None or process.started_host_mono - error_s <= end


def add_process_counts(
    tool_calls: list[dict[str, Any]],
    counts: dict[int, int],
) -> list[dict[str, Any]]:
    """Return per-call rows with event-backed process counts attached."""
    return [
        {**row, "process_count": counts.get(int(row.get("call_seq") or 0), 0)} for row in tool_calls
    ]


def _combined(rows: list[dict[str, Any]], name: str, *, peak: bool) -> int | None:
    """One counter across a call's processes, or null if any lacked it."""
    values = [row[name] for row in rows if row.get(name) is not None]
    if not rows or len(values) != len(rows):
        return None
    return max(values) if peak else sum(values)


def add_process_resources(
    tool_calls: list[dict[str, Any]],
    processes: list[dict[str, Any]],
    *,
    observation_complete: bool = True,
) -> list[dict[str, Any]]:
    """Charge each call with what the processes it alone started consumed.

    CPU and I/O are sums; the peak is the largest single process. The number is a floor, marked
    partial, whenever the call had a process it cannot own outright: one that overlapping windows
    share, one whose group had not settled, or any at all when the census lost events. A shared
    process is charged to no call.
    """
    exclusive: dict[int, list[dict[str, Any]]] = {}
    partial: set[int] = set()
    for row in processes:
        seqs = [int(seq) for seq in row.get("tool_call_seqs") or []]
        if not seqs:
            continue
        settled = bool(row.get("observed_exit")) and row.get("cpu_usec") is not None
        if len(seqs) > 1 or not settled:
            partial.update(seqs)
            continue
        exclusive.setdefault(seqs[0], []).append(row)
    charged: list[dict[str, Any]] = []
    for call in tool_calls:
        seq = int(call.get("call_seq") or 0)
        rows = exclusive.get(seq, [])
        lossy = not observation_complete and int(call.get("process_count") or 0) > 0
        charged.append(
            {
                **call,
                "process_cpu_usec": _combined(rows, "cpu_usec", peak=False),
                "process_mem_peak_bytes": _combined(rows, "mem_peak_bytes", peak=True),
                "process_io_read_bytes": _combined(rows, "io_read_bytes", peak=False),
                "process_io_write_bytes": _combined(rows, "io_write_bytes", peak=False),
                "process_resources_partial": seq in partial or lossy,
            }
        )
    return charged
