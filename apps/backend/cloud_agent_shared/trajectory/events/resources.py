"""The records that a turn's resource report stands for.

A report comes once, at the end: what the sandbox's kernel counted of the attempt, of each tool
call, and of every process it saw.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_shared.trajectory.facts import is_count
from cloud_agent_shared.trajectory.records import ATTEMPT, Note, Open, Window, known_time

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

    from cloud_agent_shared.trajectory.records import Clock, Record
    from cloud_agent_shared.trajectory.spans import Span

#: The event that says when the prompt was handed over, from which processes count their start.
TURN_STARTED: Final = "turn_started"
#: No turn is longer. What a sandbox says is taken no further, so that every date can take it.
_LONGEST_MS: Final = 7 * 24 * 3600 * 1000
#: The key of :attr:`Note.data` that has what else a report says of the attempt.
REPORT: Final = "resources"

_FACTS_OF_THE_ATTEMPT: Final = (
    "process_observer",
    "process_observation_complete",
    "process_events_lost",
    "processes_truncated",
)
_COUNTS: Final = ("cpu_usec", "mem_peak_bytes", "io_read_bytes", "io_write_bytes")
#: Of a call, the fact for what each of these says its own processes used. The rest was sampled,
#: or shared with other calls.
_OF_ITS_PROCESSES: Final = {f"process_{name}": name for name in _COUNTS}
_PLACED_OF_A_CALL: Final = (
    "call_seq",
    "tool_use_id",
    "tool_name",
    "started_at",
    "duration_ms",
)
_FACTS_OF_A_PROCESS: Final = ("pid", "ppid", "uid", "executable", "exit_code", *_COUNTS)
_PLACED_OF_A_PROCESS: Final = (
    *_FACTS_OF_A_PROCESS,
    "process_seq",
    "comm",
    "started_at",
    "duration_ms",
    "tool_call_seqs",
)


def resource_records(
    report: Mapping[str, Any], spans: Collection[Span], *, last_no: int
) -> list[Record]:
    """What ``report`` adds to a log.

    ``spans`` are its tool calls and its event :data:`TURN_STARTED`. ``last_no`` is the highest
    number of a span so far.
    """
    reported = report.get("tool_calls") or ()
    calls = _spans_of(reported, (span for span in spans if span.kind == "tool"))
    began = next((span.started_at for span in spans if span.kind == "event"), None)
    numbers = {place: call.no for place, call in calls.items()}
    of_attempt = _rest(report, *_FACTS_OF_THE_ATTEMPT, "tool_calls", "processes")
    unplaced = [_plain(call) for call in reported if call["call_seq"] not in numbers]
    if unplaced:
        of_attempt["unplaced_calls"] = unplaced
    records: list[Record] = [
        Note(
            no=ATTEMPT,
            facts=_known(report, _FACTS_OF_THE_ATTEMPT),
            data={REPORT: of_attempt},
        )
    ]
    records.extend(
        _of_call(calls[call["call_seq"]], call, report)
        for call in reported
        if call["call_seq"] in calls
    )
    records.extend(
        _of_process(no, process, numbers, began)
        for no, process in enumerate(report.get("processes") or (), last_no + 1)
    )
    return records


def _spans_of(reported: Iterable[Mapping[str, Any]], calls: Iterable[Span]) -> dict[int, Span]:
    """The span of each reported call, by its place in the report.

    Both are in the order of the calls, so the second report of an id is of the second call with
    it.
    """
    spans: dict[Any, list[Span]] = {}
    for call in sorted(calls, key=lambda span: span.no):
        spans.setdefault(call.facts.get("call_id"), []).append(call)
    found = {}
    for report in sorted(reported, key=lambda report: report["call_seq"]):
        left = spans.get(report["tool_use_id"])
        if left:
            found[report["call_seq"]] = left.pop(0)
    return found


def _times(
    span: Span, call: Mapping[str, Any]
) -> tuple[Window | None, dict[str, Any], dict[str, Any]]:
    """What a report's times say of a call, as its window, as facts, and as they came."""
    started_at, length = _moment(call.get("started_at")), call.get("duration_ms")
    told = _plain({name: call.get(name) for name in ("started_at", "duration_ms")})
    exact = call.get("timing_source") == "exact"
    if not is_count(length) or not (exact or span.clock == "stored"):
        # The host read them from the agent's output, as it read the span's own.
        return None, {}, told
    if "returned_ms" in span.facts:
        # They end where the call returned, and the span where its work was over.
        return None, {"returned_ms": length} | ({"returned_exact": True} if exact else {}), told
    if (start := started_at or span.started_at) is None:
        return None, {}, told
    # Hosts from before events had times sent the length alone.
    return Window(start, length, "exact" if exact else "read"), {}, {} if started_at else told


def _of_call(span: Span, call: Mapping[str, Any], report: Mapping[str, Any]) -> Note:
    window, facts, told = _times(span, call)
    data = _rest(call, *_PLACED_OF_A_CALL) | told
    # Of a list that was cut, a call that is not on it may have run them.
    if not report.get("tool_calls_truncated"):
        facts |= {fact: data.pop(name) for name, fact in _OF_ITS_PROCESSES.items() if name in data}
        unseen = call.get("process_count") and not report.get("process_observation_complete")
        if data.pop("process_resources_partial", False) or unseen:
            facts["process_resources_partial"] = True
    return Note(no=span.no, window=window, facts=facts, data=data)


def _of_process(
    no: int, process: Mapping[str, Any], numbers: Mapping[int, int], began: datetime | None
) -> Open:
    places = process.get("tool_call_seqs") or ()
    during = [numbers[place] for place in places if place in numbers]
    alone = len(places) == len(during) == 1
    # A call without a span is only known by its place in the report.
    unplaced = {"tool_call_seqs": list(places)} if len(during) < len(places) else {}
    started_at, after = _moment(process.get("started_at")), process.get("started_offset_ms")
    clock: Clock = "exact"
    if started_at is None and began is not None and is_count(after):
        # Hosts from before events had times counted from the turn's start, known to about a second.
        started_at, clock = began + timedelta(milliseconds=min(after, _LONGEST_MS)), "stored"
    length = process.get("duration_ms")
    ended = process.get("observed_exit") or is_count(length)
    return Open(
        no=no,
        kind="process",
        name=process["comm"] or None,
        at=known_time(started_at),
        clock=clock,
        parent=during[0] if alone else ATTEMPT,
        state="done" if ended else "open",
        duration_ms=length if is_count(length) else None,
        facts=_known(process, _FACTS_OF_A_PROCESS)
        | ({"calls": during} if during and not alone else {}),
        data=_rest(process, *_PLACED_OF_A_PROCESS) | unplaced,
    )


def _moment(told: Any) -> datetime | None:
    """A time as the control plane stored it, or as a host's JSON writes it."""
    if isinstance(told, str):
        try:
            told = datetime.fromisoformat(told)
        except ValueError:
            return None
    return known_time(told)


def _plain(call: Mapping[str, Any]) -> dict[str, Any]:
    started_at = _moment(call.get("started_at"))
    return _rest(call, "started_at") | (
        {} if started_at is None else {"started_at": started_at.isoformat()}
    )


def _known(said: Mapping[str, Any], names: Iterable[str]) -> dict[str, Any]:
    return {name: said[name] for name in names if said.get(name) is not None}


def _rest(said: Mapping[str, Any], *placed: str) -> dict[str, Any]:
    """What is left to say, without what is not known. A zero is known."""
    return {name: held for name, held in said.items() if name not in placed and held is not None}
