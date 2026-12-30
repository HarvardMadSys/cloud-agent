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
  recorded sizes.
- **Reconstructed**: the recorded texts up to this request, after the last compaction,
  from the attempt that each turn kept, without delegated agents' or this request's own
  output. Token counts are estimates.

Nothing here subtracts one number from another to say what fills the difference.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.context.context_points import (
    ContextPoint,
    context_point,
)
from cloud_agent.context.context_prefix import RequestPrefix, main_prefix, read_prefixes
from cloud_agent.domain.carried_context import CATEGORIES, Category
from cloud_agent.domain.conversation_context import (  # noqa: TC001 — Pydantic resolves Side.
    CarriedText,
    Side,
)
from cloud_agent_shared.runtime_catalog import runtimes_with

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from cloud_agent.domain.conversation_context import (
        CarriedTexts,
        ContextMark,
        ContextRequest,
        ConversationTurn,
        RequestContext,
        Requests,
        Sources,
    )

#: Entries one reconstruction lists; the largest are kept, all are counted.
MAX_REQUEST_ENTRIES = 300
#: How much of a text an entry shows.
_PREVIEW_CHARS = 200


class CompositionEntry(BaseModel):
    """One text that the request carried."""

    model_config = ConfigDict(extra="forbid")

    category: Category
    #: The tool, or the event. None for what has no name.
    name: str | None = None
    #: The step it is of, and whether it went into it or came out. None for a turn's prompt.
    span_id: str | None = None
    side: Side | None = None
    job_id: str
    turn_no: int
    #: Its place among all the texts the request carried, from 0.
    position: int = Field(ge=0)
    chars: int = Field(ge=0)
    tokens: int = Field(ge=0)
    #: It was cut when it was stored, so that it counts for too little.
    truncated: bool = False
    preview: str


class CompositionCategory(BaseModel):
    """One category's totals over every entry, not only the listed ones."""

    model_config = ConfigDict(extra="forbid")

    key: Category
    entries: int = Field(ge=0)
    chars: int = Field(ge=0)
    tokens: int = Field(ge=0)
    truncated_entries: int = Field(ge=0)


class CompositionBoundary(BaseModel):
    """The last compaction the CLI reported before this request."""

    model_config = ConfigDict(extra="forbid")

    turn_no: int


class ReconstructedComposition(BaseModel):
    """The recorded texts that the request carried."""

    model_config = ConfigDict(extra="forbid")

    categories: list[CompositionCategory]
    #: The largest, in descending order.
    entries: list[CompositionEntry]
    entries_omitted: int = Field(ge=0)
    boundary: CompositionBoundary | None = None
    #: How many recorded texts the request did not carry, by reason.
    excluded: dict[str, int]
    #: Turns a Fork copied: carried by the CLI, stored with the source conversation.
    copied_turns: int = Field(ge=0)
    #: One read lists a bounded number of texts; the earliest are not here.
    capped: bool = False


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
    #: The largest tool schemas, by name.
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


class CarriedItem(NamedTuple):
    """A text in the order of the conversation, or a turn's prompt if it has no ``text``."""

    turn: ConversationTurn
    category: Category
    tokens: int
    chars: int
    text: CarriedText | None

    @property
    def key(self) -> str:
        """Tells it from every other. A prompt has the id of its turn."""
        return self.turn.job_id if self.text is None else self.text.key


def carried_items(carried: CarriedTexts, sources: Sources) -> Iterable[CarriedItem]:
    """What a request carried, in the order of the conversation."""
    parts = {part.turn.job_id: part for part in sources.parts}
    prompts = {turn.job_id for turn in sources.prompts}
    turns = {turn.job_id: turn for turn in (*sources.prompts, *(p.turn for p in sources.parts))}
    for turn in sorted(turns.values(), key=lambda turn: turn.turn_no):
        if turn.job_id in prompts:
            yield CarriedItem(turn, "user", turn.prompt_tokens, turn.prompt_chars, None)
        part = parts.get(turn.job_id)
        if part is None:
            continue
        for text in carried.texts.get((part.attempt_id, part.compactions), ()):
            if part.before is None or text.place < part.before:
                yield CarriedItem(turn, text.category, text.tokens, text.chars, text)


def assemble_request(read: RequestContext) -> RequestComposition:
    """Put what was read of a request together. It is CPU work that grows with the conversation."""
    requests = read.carried.requests
    request = requests[read.index]
    sources = read.carried.sources[read.index]
    turn, attempt = requests.conversation.attempts[requests.conversation.places[request.attempt_id]]
    items = list(carried_items(read.carried, sources))
    platform = {"inject": 0, "skill": 0}
    recorded = []
    for item in items:
        if item.text is not None and item.text.platform:
            platform[item.category] += item.tokens
        else:
            recorded.append(item)
    snapshot = next(
        (
            mark
            for mark in reversed(read.marks)
            if mark.place < request.place and _account(mark) is not None
        ),
        None,
    )
    native = _account(snapshot) if snapshot is not None else None
    return RequestComposition(
        request=context_point(requests, read.index),
        runtime=turn.runtime,
        native=native,
        native_relation=None if snapshot is None else _relation(snapshot, request, requests, read),
        native_status=str(native.get("status") or "unknown")
        if native is not None
        else _missing_account(turn, retried=attempt is not turn.attempts[-1]),
        prefix=measured_prefix(read_prefixes(mark.data.get("prefix") for mark in read.marks)),
        platform=[
            PlatformContext(key=key, tokens=platform[key])
            for key in ("inject", "skill")
            if platform[key]
        ],
        reconstructed=_reconstructed(recorded, read, sources),
    )


def _relation(
    snapshot: ContextMark, request: ContextRequest, requests: Requests, read: RequestContext
) -> SnapshotRelation:
    """What the attempt did between the CLI's account and the request."""
    since = range(requests.next_after(snapshot.attempt_id, snapshot.place), read.index)
    return SnapshotRelation(
        requests_before=len(since),
        compacted_since=any(
            mark.compacts and snapshot.place < mark.place < request.place for mark in read.marks
        ),
    )


def _reconstructed(
    items: Sequence[CarriedItem], read: RequestContext, sources: Sources
) -> ReconstructedComposition:
    """Totals per category over every text, and the largest texts listed."""
    totals = {
        category: CompositionCategory(
            key=category, entries=0, chars=0, tokens=0, truncated_entries=0
        )
        for category in CATEGORIES
    }
    for item in items:
        known = totals[item.category]
        known.entries += 1
        known.chars += item.chars
        known.tokens += item.tokens
        known.truncated_entries += item.text is not None and item.text.cut
    # The sort is stable, so texts of one size keep their order.
    order = sorted(range(len(items)), key=lambda position: -items[position].tokens)
    conversation = read.carried.requests.conversation
    asking = sources.parts[-1].turn
    return ReconstructedComposition(
        categories=[total for total in totals.values() if total.entries],
        entries=[
            _entry(items[position], position, read.previews)
            for position in order[:MAX_REQUEST_ENTRIES]
        ],
        entries_omitted=max(0, len(items) - MAX_REQUEST_ENTRIES),
        boundary=None
        if sources.compacted_in is None
        else CompositionBoundary(turn_no=sources.compacted_in.turn_no),
        excluded=asdict(read.left_out),
        copied_turns=sum(
            turn.copied and turn.turn_no <= asking.turn_no for turn in conversation.turns
        ),
        capped=read.carried.capped,
    )


def _entry(item: CarriedItem, position: int, previews: Mapping[str, str]) -> CompositionEntry:
    text = item.text
    return CompositionEntry(
        category=item.category,
        name=None if text is None or text.name is None else text.name[:200],
        span_id=None if text is None else text.span_id,
        side=None if text is None else text.side,
        job_id=item.turn.job_id,
        turn_no=item.turn.turn_no,
        position=position,
        chars=item.chars,
        tokens=item.tokens,
        truncated=text is not None and text.cut,
        preview=" ".join(previews.get(item.key, "").split())[:_PREVIEW_CHARS],
    )


#: Runtimes that give an account of their context without adding to the conversation.
SNAPSHOT_RUNTIMES = runtimes_with(lambda entry: entry.context_snapshot)
#: States of a turn that has not settled yet, and of one that ended without settling cleanly.
_PENDING_STATES = frozenset({"queued", "waiting", "running"})
_UNSETTLED_STATES = frozenset({"failed", "cancelled"})


def _missing_account(turn: ConversationTurn, *, retried: bool) -> str:
    """Why the CLI gave no account before a request of ``turn``."""
    if turn.runtime not in SNAPSHOT_RUNTIMES:
        return "not_offered"
    if retried or turn.state in _UNSETTLED_STATES:
        return "not_settled"
    return "pending" if turn.state in _PENDING_STATES else "not_collected"


def _account(mark: ContextMark) -> dict[str, Any] | None:
    """The CLI's own account of its context, or None if ``mark`` is none."""
    if mark.name == "init" and isinstance(mark.data.get("harness"), Mapping):
        return inventory_snapshot(mark.data["harness"])
    snapshot = mark.data.get("snapshot")
    return dict(snapshot) if isinstance(snapshot, Mapping) else None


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


def measured_prefix(prefixes: Sequence[RequestPrefix]) -> MeasuredPrefix | None:
    """The prefix of the conversation's own agent among those of its attempt."""
    prefix = main_prefix(prefixes)
    if prefix is None:
        return None
    tools = prefix.tools[:MAX_REQUEST_ENTRIES]
    return MeasuredPrefix(
        system_chars=prefix.system_chars,
        system_tokens=prefix.system_tokens,
        system_parts=prefix.system_parts,
        tool_count=prefix.tool_count,
        tool_tokens=prefix.tool_tokens,
        tools=[PrefixTool(label=name, chars=chars, tokens=tokens) for name, chars, tokens in tools],
        tools_omitted=max(0, prefix.tool_count - len(tools)),
        other_prefixes=len(prefixes) - 1,
    )
