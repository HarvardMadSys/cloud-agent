"""Per-tool-call windows, the timing they give a turn, and their boundary marks.

Timestamps are taken in the sandbox manager's turn loop, where the harness line was read, not at the
control plane's insert time.
"""

from __future__ import annotations

import dataclasses
import math
import re
import shlex
import time
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent_host.cli_events.harness_event import LINE, STARTING_CALL
from cloud_agent_shared.event_payloads import TRUNCATION_NOTICE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from cloud_agent_host.observe.turn_clock import TurnClock

#: Windows kept per attempt; an overflow is reported through ``truncated``.
MAX_TOOL_CALLS = 500

#: Bounds a tool name in its row: MCP servers name their own.
MAX_TOOL_NAME = 120
#: How much of a longer name the runner gets, which masks it and then cuts it.
_SENT_TOOL_NAME = 4 * MAX_TOOL_NAME
#: A name the log may show. An ACP agent names a call after its command, which can hold a
#: secret, and nothing masks the log.
_PLAIN_NAME = re.compile(r"[\w.-]{1,120}")

#: The bound of the worker request and the database row.
MAX_TOOL_USE_ID = 200

MAX_TOOL_MARK_BYTES = 1024 * 1024


#: The non-Kata file for boundary marks, on the state mount. Kata sends them to the
#: guest-root observer instead and never trusts this agent-writable file.
TOOL_MARK_SANDBOX_PATH = "/agent-state/tool-marks.log"

#: The immutable image helper used by the CLIs' command hooks.
TOOL_MARK_HELPER = "/usr/local/libexec/freeinference-tool-mark"

#: The hook events that mark a call's boundaries, by the names both CLIs with such hooks use.
HOOK_PHASES: tuple[tuple[str, Literal["pre", "post"]], ...] = (
    ("PreToolUse", "pre"),
    ("PostToolUse", "post"),
)

#: How long a CLI waits for one mark before it goes on without it.
HOOK_TIMEOUT_S = 1

#: Bounding the charset keeps a tool argument from writing a second line into the mark file.
_MARK_ID = re.compile(r"^[A-Za-z0-9_-]{1,200}$")


@dataclass(frozen=True)
class ToolWindow:
    """When one tool call started and, if it returned, when it finished."""

    tool_use_id: str
    tool: str
    opened_mono: float
    closed_mono: float | None = None
    #: ``message``: when the event was parsed, which brackets the call from outside. ``exact``: the
    #: sandbox's own hooks marked the boundaries.
    source: Literal["message", "exact"] = "message"
    #: Whether the CLI said that the call was about to run (``STARTING_CALL``). Such a CLI, Codex,
    #: also announces the result before its post hook runs.
    start_announced: bool = False
    #: The exact boundaries on the guest's own clock, which the process journal shares; set only for
    #: marks the trusted guest observer journaled.
    opened_guest_ns: int | None = None
    closed_guest_ns: int | None = None

    @property
    def duration_ms(self) -> int | None:
        """Wall time from issue to result; ``None`` for a call that never returned."""
        if self.closed_mono is None:
            return None
        return max(0, round((self.closed_mono - self.opened_mono) * 1000))


@dataclass(frozen=True)
class ToolMark:
    """One boundary the sandbox recorded for a tool call.

    ``host_mono`` is on the sandbox manager's monotonic axis. ``guest_mono_ns`` is present only for
    a mark the trusted guest observer journaled.
    """

    host_mono: float
    phase: Literal["pre", "post"]
    tool_use_id: str
    guest_mono_ns: int | None = None


#: Why a call did, or did not, take the sandbox's own boundaries.
MarkStatus = Literal[
    "applied",
    "no_marks",
    "unpaired",
    "duplicate",
    "misordered",
    "call_open",
    "outside_window",
]


@dataclass(frozen=True)
class MarkOutcome:
    """One call's mark adoption, with the evidence a reviewer needs to check it."""

    call_seq: int
    tool: str
    status: MarkStatus
    #: How far the message-level bracket lagged the sandbox's own marks: positive means that the
    #: event reached the sandbox manager after the boundary it announces.
    open_lag_ms: int | None = None
    close_lag_ms: int | None = None
    message_duration_ms: int | None = None
    exact_duration_ms: int | None = None

    def describe(self) -> str:
        """The compact form the sandbox manager logs, one entry per call."""

        def lag(value: int | None) -> str:
            return "-" if value is None else f"{value:+d}"

        def span(value: int | None) -> str:
            return "-" if value is None else f"{value}ms"

        return (
            f"{self.call_seq}:{self.tool}:{self.status}"
            f":lag={lag(self.open_lag_ms)}/{lag(self.close_lag_ms)}"
            f":msg={span(self.message_duration_ms)}:exact={span(self.exact_duration_ms)}"
        )


@dataclass(frozen=True)
class MarkReport:
    """One turn's mark adoption: what was upgraded, and why the rest was not."""

    outcomes: tuple[MarkOutcome, ...] = ()
    #: Marks naming no retained window: a call dropped as ambiguous or never announced.
    unknown_calls: int = 0

    def describe(self) -> str:
        """One log line: the tally, then every call with its lags."""
        counts = Counter(outcome.status for outcome in self.outcomes)
        tally = " ".join(f"{status}={count}" for status, count in sorted(counts.items()))
        calls = " ".join(outcome.describe() for outcome in self.outcomes)
        return (
            f"windows={len(self.outcomes)} applied={counts['applied']}"
            f" unknown_calls={self.unknown_calls} {tally} calls=[{calls}]"
        )


def _text(value: Any) -> str:
    """A payload field as a plain string, or empty when it is not one."""
    return value.strip() if isinstance(value, str) else ""


def _sent_name(value: Any) -> str:
    """A call's name for the runner: whole, or cut with the notice that shows masking the cut."""
    name = _text(value) or "tool"
    return name if len(name) <= _SENT_TOOL_NAME else name[:_SENT_TOOL_NAME] + TRUNCATION_NOTICE


class ToolWindowTracker:
    """Turns one attempt's driver event stream into one window per call; it holds no payloads."""

    def __init__(self) -> None:
        # In issuance order, which ``call_seq`` promises; open ids point into it.
        self._windows: list[ToolWindow | None] = []
        self._open: dict[str, int] = {}
        # When a call not announced yet was about to run (``STARTING_CALL``).
        self._starting: dict[str, float] = {}
        # Once two concurrent calls reuse one id, no result can say which call it closes: both rows
        # are dropped and the id stays invalid for the rest of the attempt.
        self._ambiguous_ids: set[str] = set()
        self._dropped = 0

    def observe(self, event_type: str, payload: dict[str, Any] | None, *, mono: float) -> None:
        """Note one driver event. Anything that is not a tool boundary is ignored."""
        fields = payload or {}
        if event_type == LINE:
            starting = _text(fields.get(STARTING_CALL))
            if 0 < len(starting) <= MAX_TOOL_USE_ID and len(self._starting) < MAX_TOOL_CALLS:
                self._starting[starting] = mono
        elif event_type == "tool_use":
            tool_use_id = _text(fields.get("id"))
            if not tool_use_id or len(tool_use_id) > MAX_TOOL_USE_ID:
                # Without an id no result can be paired, and the row would say "unfinished" for
                # good.
                self._dropped += 1
                return
            if tool_use_id in self._ambiguous_ids:
                self._dropped += 1
                return
            if tool_use_id in self._open:
                dropped_index = self._open.pop(tool_use_id)
                self._windows[dropped_index] = None
                self._ambiguous_ids.add(tool_use_id)
                self._dropped += 2
                return
            if len(self._windows) >= MAX_TOOL_CALLS:
                self._dropped += 1
                return
            self._open[tool_use_id] = len(self._windows)
            starting_mono = self._starting.pop(tool_use_id, None)
            self._windows.append(
                ToolWindow(
                    tool_use_id=tool_use_id,
                    tool=_sent_name(fields.get("name")),
                    opened_mono=mono if starting_mono is None else starting_mono,
                    start_announced=starting_mono is not None,
                )
            )
        elif event_type == "tool_result":
            tool_use_id = _text(fields.get("tool_use_id"))
            index = self._open.pop(tool_use_id, None)
            window = None if index is None else self._windows[index]
            if index is not None and window is not None:
                self._windows[index] = dataclasses.replace(window, closed_mono=mono)

    def apply_marks(self, marks: Iterable[ToolMark], *, clock_error_s: float = 0.0) -> MarkReport:
        """Adopt the boundaries the sandbox's own hooks recorded, where they hold.

        A guest-journaled mark is already fenced: the observer accepted it from the immutable
        helper, under the member's UID, on a monotonic clock. Only the pairing is checked. The
        message window is no bound on it, since a short call can finish while the line announcing it
        is still in the pipe. ``clock_error_s`` bounds the error of its ``host_mono``.

        A file mark carries a converted wall clock from an agent-writable file, so both of a pair
        must land inside the message window. A CLI that runs its post hook after announcing the
        result has that mark moved back to the result first. A window that never closed is left
        alone.
        """
        retained = {window.tool_use_id for window in self._windows if window is not None}
        guest: dict[str, list[ToolMark]] = {}
        filed: dict[str, list[ToolMark]] = {}
        unknown = 0
        for mark in marks:
            if mark.phase not in {"pre", "post"}:
                continue
            if mark.tool_use_id not in retained:
                unknown += 1
                continue
            bucket = guest if mark.guest_mono_ns is not None else filed
            bucket.setdefault(mark.tool_use_id, []).append(mark)
        outcomes: list[MarkOutcome] = []
        call_seq = 0
        for index, window in enumerate(self._windows):
            if window is None:
                continue
            call_seq += 1
            # The guest journal is the authority wherever it spoke.
            candidates = guest.get(window.tool_use_id) or filed.get(window.tool_use_id) or []
            outcome, adopted = _adopt(window, call_seq, candidates, clock_error_s=clock_error_s)
            outcomes.append(outcome)
            if adopted is not None:
                self._windows[index] = adopted
        return MarkReport(outcomes=tuple(outcomes), unknown_calls=unknown)

    def windows(self) -> list[ToolWindow]:
        """Every call this attempt issued, in order, those still open at the end included."""
        return [window for window in self._windows if window is not None]

    @property
    def truncated(self) -> bool:
        """Whether this attempt issued more calls than are being reported."""
        return self._dropped > 0


def _milliseconds(seconds: float) -> int | None:
    """``seconds`` in whole milliseconds, or ``None`` when a file mark's clock makes it no number."""
    value = seconds * 1000
    return round(value) if math.isfinite(value) else None


def _no_later_than_announced(post: ToolMark, window: ToolWindow, clock_error_s: float) -> ToolMark:
    """``post``, moved back to when the call's result was announced if it was made after that.

    Codex announces a command's end when its process exits, and runs its post hook after that:
    minutes later for a command left in the background, whose output the model collects then. A
    CLI that announces the result after its hook, as Claude Code does, never has a later guest
    mark than the clock error allows, and a later file mark of its call stays refused.
    """
    if window.closed_mono is None:
        return post
    if post.guest_mono_ns is None:
        if window.start_announced and post.host_mono > window.closed_mono:
            return dataclasses.replace(post, host_mono=window.closed_mono)
        return post
    late_s = post.host_mono - (window.closed_mono + clock_error_s)
    if late_s <= 0:
        return post
    return dataclasses.replace(
        post,
        host_mono=post.host_mono - late_s,
        guest_mono_ns=post.guest_mono_ns - round(late_s * 1_000_000_000),
    )


def _adopt(
    window: ToolWindow,
    call_seq: int,
    candidates: list[ToolMark],
    *,
    clock_error_s: float,
) -> tuple[MarkOutcome, ToolWindow | None]:
    """Judge one call's marks; the window comes back narrowed only on ``applied``."""

    def outcome(status: MarkStatus, **evidence: int | None) -> MarkOutcome:
        return MarkOutcome(
            call_seq=call_seq,
            tool=window.tool if _PLAIN_NAME.fullmatch(window.tool) else "tool",
            status=status,
            message_duration_ms=window.duration_ms,
            **evidence,
        )

    if not candidates:
        return outcome("no_marks"), None
    pres = [mark for mark in candidates if mark.phase == "pre"]
    posts = [mark for mark in candidates if mark.phase == "post"]
    if len(pres) > 1 or len(posts) > 1:
        # Ambiguity, not precision: a reused id could cross-pair two calls.
        return outcome("duplicate"), None
    if not pres or not posts:
        return outcome("unpaired"), None
    pre, post = pres[0], posts[0]
    open_lag_ms = _milliseconds(window.opened_mono - pre.host_mono)
    close_lag_ms = (
        None if window.closed_mono is None else _milliseconds(window.closed_mono - post.host_mono)
    )
    post = _no_later_than_announced(post, window, clock_error_s)
    guest_bounds: tuple[int, int] | None = None
    exact_ms: int | None
    if pre.guest_mono_ns is not None and post.guest_mono_ns is not None:
        elapsed_ns = post.guest_mono_ns - pre.guest_mono_ns
        misordered = elapsed_ns < 0
        exact_ms = round(elapsed_ns / 1_000_000)
        guest_bounds = (pre.guest_mono_ns, post.guest_mono_ns)
    else:
        elapsed_s = post.host_mono - pre.host_mono
        misordered = elapsed_s < 0
        exact_ms = _milliseconds(elapsed_s)
    if misordered:
        return outcome("misordered", open_lag_ms=open_lag_ms, close_lag_ms=close_lag_ms), None
    if window.closed_mono is None:
        return outcome("call_open", open_lag_ms=open_lag_ms, exact_duration_ms=exact_ms), None
    evidence = {
        "open_lag_ms": open_lag_ms,
        "close_lag_ms": close_lag_ms,
        "exact_duration_ms": exact_ms,
    }
    if guest_bounds is None and not (
        window.opened_mono <= pre.host_mono and post.host_mono <= window.closed_mono
    ):
        return outcome("outside_window", **evidence), None
    adopted = dataclasses.replace(
        window,
        opened_mono=pre.host_mono,
        closed_mono=post.host_mono,
        source="exact",
        opened_guest_ns=None if guest_bounds is None else guest_bounds[0],
        closed_guest_ns=None if guest_bounds is None else guest_bounds[1],
    )
    return outcome("applied", **evidence), adopted


def tool_call_rows(windows: list[ToolWindow], *, clock: TurnClock) -> list[dict[str, Any]]:
    """One row per tool call, in the order issued, with its timing.

    ``started_at`` and ``duration_ms`` have the one ``timing_source``.
    """
    return [
        {
            "call_seq": call_seq,
            "tool_use_id": window.tool_use_id,
            "tool_name": window.tool,
            "timing_source": window.source,
            "started_at": clock.utc(window.opened_mono),
            "duration_ms": window.duration_ms,
        }
        for call_seq, window in enumerate(windows, start=1)
    ]


def tool_time_ms(windows: list[ToolWindow]) -> int | None:
    """How long the turn spent inside tool calls: the union, never the sum.

    ``None`` while any call is unfinished, rather than counting it as non-tool time.
    """
    if any(window.closed_mono is None for window in windows):
        return None
    spans = sorted((w.opened_mono, w.closed_mono) for w in windows if w.closed_mono is not None)
    total = 0.0
    covered = -math.inf
    for start, end in spans:
        total += max(0.0, end - max(start, covered))
        covered = max(covered, end)
    return max(0, round(total * 1000))


def hook_command(phase: Literal["pre", "post"]) -> str:
    """The shell command a CLI's tool hook runs to mark one boundary of the call.

    Passive by contract: the shell ``exec``s one immutable image helper, which timestamps before
    reading stdin and always exits zero.
    """
    helper = shlex.quote(TOOL_MARK_HELPER)
    marks = shlex.quote(TOOL_MARK_SANDBOX_PATH)
    return f"if [ -x {helper} ]; then exec {helper} {phase} {marks}; fi; exit 0"


def hook_settings() -> dict[str, Any]:
    """The claude-code settings that make a turn's tool boundaries visible."""
    return {
        "hooks": {
            event: [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": hook_command(phase),
                            "timeout": HOOK_TIMEOUT_S,
                        }
                    ],
                }
            ]
            for event, phase in HOOK_PHASES
        }
    }


class ToolMarkReader:
    """Reads this turn's boundary marks from a non-Kata sandbox's mark file.

    Built at turn start to remember where the file already ended: a resident session appends every
    turn's marks to it. Marks carry a wall clock and samples a monotonic one, so the offset between
    them is taken here once.
    """

    def __init__(self, size: Callable[[], int], read: Callable[[int, int], bytes]) -> None:
        self._read = read
        try:
            self._offset: int | None = max(0, size())
        except Exception:
            # Reading from zero could replay an older turn's marks.
            self._offset = None
        self._wall0 = time.time()
        self._mono0 = time.monotonic()

    def read(self) -> list[ToolMark]:
        """This turn's marks on the sampler's monotonic axis; empty on any failure."""
        if self._offset is None:
            return []
        try:
            payload = self._read(self._offset, MAX_TOOL_MARK_BYTES)
            lines = payload.decode("utf-8", "replace").splitlines()
        except Exception:
            return []
        marks: list[ToolMark] = []
        for line in lines:
            fields = line.split()
            if len(fields) != 3 or fields[1] not in ("pre", "post"):
                continue
            if not _MARK_ID.match(fields[2]):
                continue
            try:
                wall = float(fields[0])
            except ValueError:
                continue
            if not math.isfinite(wall):
                # ``float`` also reads "nan" and "inf".
                continue
            phase: Literal["pre", "post"] = "pre" if fields[1] == "pre" else "post"
            marks.append(
                ToolMark(
                    host_mono=self._mono0 + (wall - self._wall0),
                    phase=phase,
                    tool_use_id=fields[2],
                )
            )
        return marks
