"""What one model request carried, as far as the platform can tell.

- **Provider input**: the request's own reported input; cache reads and writes are a
  split of it, never added.
- **CLI's own account**: only where it can be read without holding the conversation.
  OpenCode and Kilo list what a turn's first request is sent with; Claude Code names
  its tools and MCP servers, without sizes. Claude's size breakdown and pi's context
  are answered only over the conversation's own channel, so neither is asked.
- **Measured prefix**: the system prompt and tool schemas the member's request meter
  measured, sizes only.
- **Platform context**: what the platform wrapped the carried turns' prompts in, from
  recorded sizes, counted as the Context view's request vectors count it.
- **Reconstructed**: the stored content up to this request, after the last compaction,
  from the attempt that carried each turn, without delegated agents' content or this
  request's own output. Token counts are estimates.

Nothing here subtracts one number from another to say what fills the difference.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.context.context_dashboard import platform_key, platform_tokens
from cloud_agent.context.context_profile import main_prefix
from cloud_agent.context.context_view import ContextPoint  # noqa: TC001 — Pydantic resolves it.
from cloud_agent_shared.runtime_catalog import runtimes_with
from cloud_agent_shared.text_tokens import estimate_from_counts

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Entries one reconstruction lists; the largest are kept, all are counted.
MAX_REQUEST_ENTRIES = 300
#: Runtimes whose usage report follows the response it measures: assistant content
#: since the previous report is this request's own output.
_REPORT_AFTER_RESPONSE = frozenset({"codex_token_usage", "opencode_step"})
_ASSISTANT_KINDS = frozenset({"message", "thinking", "tool_use"})

Category = Literal[
    "user_messages",
    "assistant",
    "reasoning",
    "tool_calls",
    "tool_results",
    "compaction_summary",
    "injected",
]
CATEGORY_ORDER: tuple[Category, ...] = (
    "compaction_summary",
    "injected",
    "user_messages",
    "assistant",
    "reasoning",
    "tool_calls",
    "tool_results",
)
_EVENT_CATEGORY: dict[str, Category] = {
    "message": "assistant",
    "thinking": "reasoning",
    "tool_use": "tool_calls",
    "tool_result": "tool_results",
    "user_message": "user_messages",
}


class CompositionEntry(BaseModel):
    """One piece of stored content this request is reconstructed to carry."""

    model_config = ConfigDict(extra="forbid")

    category: str
    label: str
    #: The stored event; None for a turn's prompt, which is stored on the turn.
    event_id: int | None = None
    job_id: str
    turn_no: int
    chars: int = Field(ge=0)
    tokens: int = Field(ge=0)
    #: The stored copy is a clipped preview: chars and tokens undercount.
    truncated: bool = False
    preview: str


class CompositionCategory(BaseModel):
    """One category's totals over every entry, not only the listed ones."""

    model_config = ConfigDict(extra="forbid")

    key: str
    entries: int = Field(ge=0)
    chars: int = Field(ge=0)
    tokens: int = Field(ge=0)
    truncated_entries: int = Field(ge=0)


class CompositionBoundary(BaseModel):
    """The last compaction the CLI reported before this request."""

    model_config = ConfigDict(extra="forbid")

    turn_no: int


class ReconstructedComposition(BaseModel):
    """Stored content selected for this request, in transcript order."""

    model_config = ConfigDict(extra="forbid")

    categories: list[CompositionCategory]
    entries: list[CompositionEntry]
    entries_omitted: int = Field(ge=0)
    boundary: CompositionBoundary | None = None
    #: Entries of stored content counted out of this request, by reason.
    excluded: dict[str, int]
    #: Turns a Fork copied: carried by the CLI, stored with the source conversation.
    copied_turns: int = Field(ge=0)
    #: One read lists a bounded number of events; the earliest are not here.
    events_capped: bool = False


class SnapshotRelation(BaseModel):
    """How the CLI's account relates to this request: read when its turn started."""

    model_config = ConfigDict(extra="forbid")

    #: Requests of the same turn made after the read and before this one.
    requests_before: int = Field(ge=0)
    #: A compaction of the same turn came between the read and this request.
    compacted_since: bool = False


class PrefixTool(BaseModel):
    """One tool schema a request sent, by its name."""

    model_config = ConfigDict(extra="forbid")

    label: str
    chars: int = Field(ge=0)
    tokens: int = Field(ge=0)


class MeasuredPrefix(BaseModel):
    """What the request's attempt sent ahead of the conversation, as its meter measured it."""

    model_config = ConfigDict(extra="forbid")

    system_chars: int = Field(ge=0)
    system_tokens: int = Field(ge=0)
    system_parts: int = Field(ge=0)
    tool_count: int = Field(ge=0)
    tool_tokens: int = Field(ge=0)
    #: The largest tool schemas, by name; empty when the record was not read.
    tools: list[PrefixTool]
    tools_omitted: int = Field(ge=0)
    #: Other prefixes the attempt's requests sent: delegated agents', a title's.
    other_prefixes: int = Field(ge=0)


class PlatformContext(BaseModel):
    """What the platform wrapped the carried turns' prompts in, by category (estimate)."""

    model_config = ConfigDict(extra="forbid")

    key: Literal["inject", "skill"]
    tokens: int = Field(ge=0)


class RequestComposition(BaseModel):
    """Everything known about what one model request carried."""

    model_config = ConfigDict(extra="forbid")

    request: ContextPoint
    runtime: str | None = None
    #: The CLI's own account, as stored; None when there is none.
    native: dict[str, Any] | None = None
    native_relation: SnapshotRelation | None = None
    #: The account's own status, or why there is none: ``not_offered`` (no read that
    #: leaves the conversation alone), ``pending`` (the turn is running), ``not_settled``
    #: (the attempt was retried, failed or cancelled first), ``not_collected`` (the
    #: turn predates collection, or the read was dropped).
    native_status: str
    #: None when the request meter measured nothing.
    prefix: MeasuredPrefix | None = None
    platform: list[PlatformContext] = Field(default_factory=list)
    reconstructed: ReconstructedComposition


@dataclass(slots=True)
class _Totals:
    """One category's running totals; its model is built once, from the sums."""

    entries: int = 0
    chars: int = 0
    tokens: int = 0
    truncated: int = 0

    def category(self, key: str) -> CompositionCategory:
        return CompositionCategory(
            key=key,
            entries=self.entries,
            chars=self.chars,
            tokens=self.tokens,
            truncated_entries=self.truncated,
        )


#: One carried item: ``(category, label, event_id, job_id, turn_no, chars, tokens,
#: truncated, preview)``, label and preview as stored. A tuple, not a model per item:
#: only listed entries become models (:func:`_listed`), and the cyclic collector stops
#: tracking a tuple of plain values at its first pass.
_Item = tuple[str, str, int | None, str, int, int, int, bool, Any]


@dataclass
class _Walk:
    """Running state while stored content is assigned to this request."""

    entries: list[_Item] = field(default_factory=list)
    excluded: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(
            ("compacted", "superseded_attempts", "subagent", "this_request_output"), 0
        )
    )


def row_tokens(row: Mapping[str, Any]) -> int:
    """A projected row's recorded size, estimated in tokens."""
    ascii_chars, cjk = int(row.get("ascii") or 0), int(row.get("cjk") or 0)
    other = int(row.get("chars") or 0) - ascii_chars - cjk
    return estimate_from_counts(ascii_chars, cjk, other)


def _item(row: Mapping[str, Any], category: str, label: str, job_id: str, turn_no: int) -> _Item:
    chars = int(row.get("chars") or 0)
    stored = row.get("stored_chars")
    truncated = bool(row.get("truncated")) or (isinstance(stored, int) and stored > chars)
    return (
        category,
        label,
        row.get("id"),
        job_id,
        turn_no,
        chars,
        row_tokens(row),
        truncated,
        row.get("preview"),
    )


def _listed(item: _Item) -> CompositionEntry:
    """A listed item's model, its label and preview clipped for display."""
    category, label, event_id, job_id, turn_no, chars, tokens, truncated, preview = item
    return CompositionEntry(
        category=category,
        label=label[:200],
        event_id=event_id,
        job_id=job_id,
        turn_no=turn_no,
        chars=chars,
        tokens=tokens,
        truncated=truncated,
        preview=" ".join(str(preview or "").split())[:200],
    )


def event_category(row: Mapping[str, Any]) -> str | None:
    """The composition category of a projected row, or None when it is no content."""
    kind = str(row.get("event_type") or "")
    if kind == "lifecycle":
        phase = row.get("phase")
        if phase == "compaction_summary" or (phase == "compact_boundary" and row.get("chars")):
            return "compaction_summary"
        return "injected" if phase == "context_injection" else None
    return _EVENT_CATEGORY.get(kind)


@dataclass(frozen=True)
class RequestScope:
    """Where the selected request sits, as the walk needs it."""

    attempt_id: int
    seq: int
    usage_id: str | None
    #: The previous request's report in the same attempt (0 when none).
    previous_report_seq: int
    report_after_response: bool
    #: ``(turn_no, attempt_rank, seq)`` of the last compaction before it.
    boundary_key: tuple[int, int, int] | None


def row_reason(
    row: Mapping[str, Any], key: tuple[int, int, int], scope: RequestScope
) -> str | None:
    """Why stored content is not counted as carried, or None when it is."""
    if row.get("subagent"):
        return "subagent"
    if scope.boundary_key is not None and key < scope.boundary_key:
        return "compacted"
    if row.get("attempt_id") != scope.attempt_id or row.get("event_type") not in _ASSISTANT_KINDS:
        return None
    if scope.usage_id and row.get("usage_id") == scope.usage_id:
        return "this_request_output"
    if scope.report_after_response and int(row.get("seq") or 0) > scope.previous_report_seq:
        return "this_request_output"
    return None


def walk_composition(
    *,
    scope: RequestScope,
    turns: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    superseded: int,
    tool_names: Mapping[str, str],
) -> _Walk:
    """Assign each stored item of the carried turns to this request or a reason.

    ``events`` are the carried attempts' projected rows with ``turn_no`` and ``attempt_rank``.
    """
    walk = _Walk()
    for turn in turns:
        row = {**turn, "id": None}
        if scope.boundary_key is not None and (int(turn["turn_no"]), -1, 0) < scope.boundary_key:
            walk.excluded["compacted"] += 1
            continue
        walk.entries.append(
            _item(row, "user_messages", "prompt", str(turn["job_id"]), int(turn["turn_no"]))
        )
    for event in events:
        category = event_category(event)
        if category is None:
            continue
        key = (int(event["turn_no"]), int(event["attempt_rank"]), int(event.get("seq") or 0))
        reason = row_reason(event, key, scope)
        if reason is not None:
            walk.excluded[reason] += 1
            continue
        label = str(event.get("name") or "")
        if category == "tool_results":
            label = tool_names.get(str(event.get("tool_use_id") or ""), "") or "tool result"
        walk.entries.append(
            _item(event, category, label or category, str(event["job_id"]), int(event["turn_no"]))
        )
    walk.excluded["superseded_attempts"] += superseded
    return walk


def reconstructed(
    walk: _Walk,
    *,
    boundary_key: tuple[int, int, int] | None,
    copied_turns: int,
    events_capped: bool,
) -> ReconstructedComposition:
    """Totals per category over every entry, and the largest entries listed."""
    totals: dict[str, _Totals] = {}
    for category, _, _, _, _, chars, tokens, truncated, _ in walk.entries:
        known = totals.setdefault(category, _Totals())
        known.entries += 1
        known.chars += chars
        known.tokens += tokens
        known.truncated += truncated
    # By tokens, largest first; the sort is stable, so equal tokens keep transcript order.
    kept = sorted(walk.entries, key=lambda item: -item[6])[:MAX_REQUEST_ENTRIES]
    return ReconstructedComposition(
        categories=[totals[key].category(key) for key in CATEGORY_ORDER if key in totals],
        entries=[_listed(item) for item in kept],
        entries_omitted=len(walk.entries) - len(kept),
        boundary=CompositionBoundary(turn_no=boundary_key[0]) if boundary_key else None,
        excluded=walk.excluded,
        copied_turns=copied_turns,
        events_capped=events_capped,
    )


def report_after_response(sources: Sequence[str]) -> bool:
    """Whether this attempt's usage reports follow the responses they measure."""
    return bool(_REPORT_AFTER_RESPONSE.intersection(sources))


#: Runtimes with a read that leaves the conversation alone.
SNAPSHOT_RUNTIMES = runtimes_with(lambda entry: entry.context_snapshot)


@dataclass(frozen=True)
class LocatedRequest:
    """A request found in its conversation, with what the reads need."""

    point: ContextPoint
    runtime: str | None
    carried_attempts: dict[int, tuple[str, int, int]]
    superseded_attempts: list[int]
    carried_jobs: list[str]
    copied_turns: int
    boundary_key: tuple[int, int, int] | None
    previous_report_seq: int
    report_after_response: bool
    snapshot_event_id: int | None
    snapshot_status: str | None
    requests_before: int
    compacted_since: bool
    #: The request's attempt was followed by another of the same turn.
    retried: bool = False
    job_state: str | None = None
    #: The attempt's measured prefix, and how many others its requests sent.
    prefix: Mapping[str, Any] | None = None
    other_prefixes: int = 0
    #: What the platform wrapped the carried turns' prompts in, by category.
    platform: Mapping[str, int] = field(default_factory=dict)


def _boundary(
    carried: Mapping[int, tuple[str, int, int]],
    profiles: Mapping[int, Mapping[str, Any]],
    before: tuple[int, int, int],
) -> tuple[int, int, int] | None:
    """``(turn_no, attempt_rank, seq)`` of the last completed compaction before ``before``."""
    keys = [
        (turn_no, rank, int(compaction.get("seq") or 0))
        for attempt_id, (_, turn_no, rank) in carried.items()
        for compaction in (profiles.get(attempt_id) or {}).get("compactions") or []
        if compaction.get("completed") is not False
    ]
    return max((key for key in keys if key < before), default=None)


def platform_context(
    carried: Mapping[int, tuple[str, int, int]],
    profiles: Mapping[int, Mapping[str, Any]],
    boundary_key: tuple[int, int, int] | None,
) -> dict[str, int]:
    """What the platform wrapped each carried attempt's prompt in, by category.

    A wrapping is recorded when its attempt starts, so a later compaction drops it.
    """
    totals: dict[str, int] = {}
    for attempt_id, (_, turn_no, rank) in carried.items():
        for event in (profiles.get(attempt_id) or {}).get("events") or []:
            key = platform_key(event)
            if key is None:
                continue
            if boundary_key is not None and (turn_no, rank, int(event.get("seq") or 0)) < (
                boundary_key
            ):
                continue
            totals[key] = totals.get(key, 0) + platform_tokens(event)
    return totals


def locate_request(
    *,
    point: ContextPoint,
    jobs: Sequence[Mapping[str, Any]],
    attempts: Sequence[Mapping[str, Any]],
) -> LocatedRequest:
    """What surrounds ``point``, a request the Context view lists, for the reads to come."""
    by_job: dict[str, list[int]] = {}
    for attempt in attempts:
        by_job.setdefault(str(attempt["job_id"]), []).append(int(attempt["attempt_id"]))
    turn_of = {str(job["job_id"]): int(job.get("turn_no") or 1) for job in jobs}
    profiles = {int(a["attempt_id"]): a.get("profile") or {} for a in attempts}
    carried: dict[int, tuple[str, int, int]] = {}
    superseded: list[int] = []
    rank_a = 0
    retried = False
    for job in jobs:
        job_id = str(job["job_id"])
        turn_no = turn_of[job_id]
        ids = by_job.get(job_id, [])
        if turn_no > point.turn_no or not ids:
            continue
        chosen = point.attempt_id if job_id == point.job_id else ids[-1]
        rank = ids.index(chosen) if chosen in ids else len(ids) - 1
        carried[chosen] = (job_id, turn_no, rank)
        superseded.extend(ids[:rank])
        if job_id == point.job_id:
            rank_a = rank
            retried = rank < len(ids) - 1
    before = (point.turn_no, rank_a, point.seq)
    boundary_key = _boundary(carried, profiles, before)
    profile = profiles.get(point.attempt_id) or {}
    reports = [raw[0] for raw in profile.get("requests") or [] if raw and raw[0] < point.seq]
    # Reads happen as a turn starts, so the latest one before this request's report is
    # this turn's, made before its first request was sent.
    snapshot = next(
        (
            snap
            for snap in reversed(profile.get("snapshots") or [])
            if int(snap.get("seq") or 0) < point.seq
        ),
        None,
    )
    before_it = 0
    compacted_since = False
    if snapshot is not None:
        read_at = int(snapshot["seq"])
        before_it = sum(1 for seq in reports if seq > read_at)
        compacted_since = any(
            read_at < int(compaction.get("seq") or 0) < point.seq
            and compaction.get("completed") is not False
            for compaction in profile.get("compactions") or []
        )
    job = next((j for j in jobs if str(j["job_id"]) == point.job_id), {})
    return LocatedRequest(
        point=point,
        runtime=job.get("runtime"),
        carried_attempts=carried,
        superseded_attempts=superseded,
        carried_jobs=[
            str(j["job_id"])
            for j in jobs
            if turn_of[str(j["job_id"])] <= point.turn_no and not j.get("copied")
        ],
        copied_turns=sum(
            1 for j in jobs if j.get("copied") and turn_of[str(j["job_id"])] <= point.turn_no
        ),
        boundary_key=boundary_key,
        previous_report_seq=max(reports, default=0),
        report_after_response=report_after_response(profile.get("sources") or []),
        snapshot_event_id=snapshot.get("event_id") if snapshot else None,
        snapshot_status=str(snapshot.get("status")) if snapshot else None,
        requests_before=before_it,
        compacted_since=compacted_since,
        retried=retried,
        job_state=job.get("state"),
        prefix=main_prefix(profile),
        platform=platform_context(carried, profiles, boundary_key),
        other_prefixes=max(
            0, len(profile.get("prefixes") or []) + int(profile.get("prefixes_omitted") or 0) - 1
        ),
    )


#: Job states of a turn that has not settled yet.
_PENDING_JOB_STATES = frozenset({"queued", "waiting", "running"})
#: Job states of a turn that ended without settling cleanly.
_UNSETTLED_JOB_STATES = frozenset({"failed", "cancelled"})


def _missing_snapshot(located: LocatedRequest) -> str:
    """Why a request has no read before it in its attempt."""
    if located.runtime not in SNAPSHOT_RUNTIMES:
        return "not_offered"
    if located.retried or located.job_state in _UNSETTLED_JOB_STATES:
        return "not_settled"
    if located.job_state in _PENDING_JOB_STATES:
        return "pending"
    return "not_collected"


#: Categories Claude Code's start-up line says nothing about.
_INVENTORY_NOT_EXPOSED = ("system_prompt", "instructions", "skills")


def inventory_snapshot(harness: Any) -> dict[str, Any]:
    """Claude Code's start-up report as an account: names offered, no sizes.

    An MCP server's tool is named ``mcp__<server>__<tool>``. A size is absent, not zero.
    """
    harness = harness if isinstance(harness, Mapping) else {}
    tools = [name for name in harness.get("tools") or [] if isinstance(name, str)]
    entries: list[dict[str, Any]] = []
    for name in tools[:MAX_REQUEST_ENTRIES]:
        server = name.split("__")[1] if name.startswith("mcp__") and name.count("__") >= 2 else None
        entry: dict[str, Any] = {
            "category": "mcp_tools" if server else "tool_definitions",
            "label": name[:200],
            "tokens": None,
        }
        if server:
            entry["source"] = server[:200]
        entries.append(entry)
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry["category"]] = counts.get(entry["category"], 0) + 1
    categories = [
        {"key": key, "tokens": None, "entries": counts[key], "exposed": True}
        for key in ("tool_definitions", "mcp_tools")
        if key in counts
    ] + [{"key": key, "tokens": None, "exposed": False} for key in _INVENTORY_NOT_EXPOSED]
    servers = [
        {"name": str(item.get("name") or "")[:200], "status": item.get("status")}
        for item in harness.get("mcp_servers") or []
        if isinstance(item, Mapping)
    ]
    return {
        "source": "claude_init",
        "status": "ok",
        "token_basis": "names_only",
        "categories": categories,
        "entries": entries,
        "entries_omitted": max(0, len(tools) - len(entries)),
        "mcp_servers": servers[:MAX_REQUEST_ENTRIES],
    }


def assemble_request(
    *,
    located: LocatedRequest,
    usage_id: str | None,
    prompts: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    superseded: int,
    snapshot: Mapping[str, Any] | None,
    events_capped: bool,
    prefix_record: Mapping[str, Any] | None = None,
) -> RequestComposition:
    """Put the reads together into the request's composition.

    ``prefix_record`` is the measured prefix's stored record, for its tools' names.
    """
    carried = located.carried_attempts
    ranked = []
    for row in events:
        owner = carried.get(int(row["attempt_id"]))
        if owner is not None:
            ranked.append(
                {**row, "job_id": owner[0], "turn_no": owner[1], "attempt_rank": owner[2]}
            )
    ranked.sort(key=lambda row: (row["turn_no"], row["attempt_rank"], int(row.get("seq") or 0)))
    tool_names = {
        str(row["call_id"]): str(row.get("name") or "")
        for row in ranked
        if row.get("event_type") == "tool_use" and row.get("call_id")
    }
    scope = RequestScope(
        attempt_id=located.point.attempt_id,
        seq=located.point.seq,
        usage_id=usage_id,
        previous_report_seq=located.previous_report_seq,
        report_after_response=located.report_after_response,
        boundary_key=located.boundary_key,
    )
    walk = walk_composition(
        scope=scope, turns=prompts, events=ranked, superseded=superseded, tool_names=tool_names
    )
    if snapshot is not None and snapshot.get("source") == "claude_init":
        snapshot = inventory_snapshot(snapshot.get("harness"))
    if snapshot is not None:
        native_status = str(snapshot.get("status") or "unknown")
    elif located.snapshot_status is not None:
        native_status = located.snapshot_status
    else:
        native_status = _missing_snapshot(located)
    return RequestComposition(
        request=located.point,
        runtime=located.runtime,
        native=dict(snapshot) if snapshot is not None else None,
        native_relation=(
            SnapshotRelation(
                requests_before=located.requests_before,
                compacted_since=located.compacted_since,
            )
            if located.snapshot_event_id is not None
            else None
        ),
        native_status=native_status,
        prefix=measured_prefix(located, prefix_record),
        platform=[
            PlatformContext(key=key, tokens=located.platform[key])
            for key in ("inject", "skill")
            if located.platform.get(key)
        ],
        reconstructed=reconstructed(
            walk,
            boundary_key=located.boundary_key,
            copied_turns=located.copied_turns,
            events_capped=events_capped,
        ),
    )


def measured_prefix(
    located: LocatedRequest, record: Mapping[str, Any] | None
) -> MeasuredPrefix | None:
    """The request's measured prefix, with its tools named when the record was read."""
    prefix = located.prefix
    if prefix is None:
        return None
    tools: list[PrefixTool] = []
    entries = (record or {}).get("entries")
    for entry in entries if isinstance(entries, list) else []:
        if not (isinstance(entry, list) and len(entry) == 4 and isinstance(entry[0], str)):
            continue
        chars, ascii_chars, cjk = (
            int(value) if isinstance(value, int) else 0 for value in entry[1:]
        )
        tools.append(
            PrefixTool(
                label=entry[0][:200],
                chars=max(0, chars),
                tokens=estimate_from_counts(ascii_chars, cjk, chars - ascii_chars - cjk),
            )
        )
    tools = tools[:MAX_REQUEST_ENTRIES]
    return MeasuredPrefix(
        system_chars=int(prefix.get("system_chars") or 0),
        system_tokens=int(prefix.get("system_tokens") or 0),
        system_parts=int(prefix.get("system_parts") or 0),
        tool_count=int(prefix.get("tool_count") or 0),
        tool_tokens=int(prefix.get("tool_tokens") or 0),
        tools=tools,
        tools_omitted=max(0, int(prefix.get("tool_count") or 0) - len(tools)),
        other_prefixes=located.other_prefixes,
    )
