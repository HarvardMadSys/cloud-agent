"""Normalized event vocabulary and bounded text and harness projections."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.event_payloads import (
    MAX_SESSION_TITLE_CHARS,
    SESSION_TITLE,
    TRUNCATION_NOTICE,
    bound_event_payload,
)

if TYPE_CHECKING:
    from collections.abc import Container

    from cloud_agent_shared.secret_redaction import SecretRedactor

#: Normalized event kinds, in lockstep with ``agent_job_events.event_type`` and the
#: frontend's ``types.ts``; anything else is reported as ``raw``. The request meter adds
#: ``cloud_agent_shared.model_request.MODEL_REQUEST``, and the runner
#: ``cloud_agent_shared.trajectory.stages.STAGE``, neither of which a CLI reports.
THINKING = "thinking"
MESSAGE = "message"
TOOL_USE = "tool_use"
TOOL_RESULT = "tool_result"
DIFF = "diff"
USAGE = "usage"
ERROR = "error"
LIFECYCLE = "lifecycle"
RAW = "raw"

#: Starts an error's text when the CLI's own server hung or broke and the agent reported
#: nothing. Kept in step with ``turn_failures`` in the control plane and ``jobState.ts``.
SERVER_FAILED_PREFIX = "agent server failed: "

#: Under this key a payload names each text field the runner still has to cut, with how
#: many characters of it to keep. No stored event carries it.
TEXT_LIMITS = "text_limits"
#: How much of its line a ``raw`` event's ``text`` keeps.
RAW_TEXT_CHARS = 4000
#: How much an injected context text or a compaction summary keeps.
CONTEXT_TEXT_CHARS = 4000
#: How many times its limit a field may run to and still reach the runner whole: room for
#: masking to shorten it, well inside the payload bound.
_SENT_PER_KEPT = 4


def cut_by_runner(payload: dict[str, Any], **limits: int) -> dict[str, Any]:
    """``payload``, its text fields longer than their ``limits`` left for the runner to cut.

    Cut before the runner masks it, a field could keep a piece of a secret that no
    masking finds. So it goes whole, or cut far past its limit with the truncation
    notice, which makes masking hide the start of a value that cut split.
    """
    long = {
        name: limit
        for name, limit in limits.items()
        if isinstance(payload.get(name), str) and len(payload[name]) > limit
    }
    if not long:
        return payload
    sent = {name: _sent(payload[name], limit) for name, limit in long.items()}
    return {**payload, **sent, TEXT_LIMITS: long}


def cut_once_masked(payload: dict[str, Any], redactor: SecretRedactor) -> dict[str, Any]:
    """``payload`` as the runner relays it: each field :data:`TEXT_LIMITS` names masked, then cut."""
    if TEXT_LIMITS not in payload:
        return payload
    limits = payload[TEXT_LIMITS]
    kept = {name: value for name, value in payload.items() if name != TEXT_LIMITS}
    for name, limit in (limits if isinstance(limits, dict) else {}).items():
        if isinstance(kept.get(name), str) and isinstance(limit, int):
            kept[name] = redactor.head(kept[name], limit)
    return kept


def sent_whole_chars(limit: int) -> int:
    """How long a field that keeps ``limit`` characters may be and reach the runner whole."""
    return _SENT_PER_KEPT * limit


def one_of(value: object, names: Container[str]) -> bool:
    """Whether ``value``, read from a CLI's line, is one of ``names``; no unhashable value is."""
    return isinstance(value, str) and value in names


def raw_payload(line: str, /, **fields: Any) -> dict[str, Any]:
    """A ``raw`` event's payload: ``line`` as its ``text``, which keeps :data:`RAW_TEXT_CHARS`."""
    return cut_by_runner({"text": line, **fields}, text=RAW_TEXT_CHARS)


def context_payload(text: str, **fields: Any) -> dict[str, Any]:
    """A payload whose ``text`` entered the model's context, cut to :data:`CONTEXT_TEXT_CHARS`."""
    return cut_by_runner(
        {
            **fields,
            "text": text,
            "chars": len(text),
            **({"truncated": True} if len(text) > CONTEXT_TEXT_CHARS else {}),
        },
        text=CONTEXT_TEXT_CHARS,
    )


def session_title_payload(title: object) -> dict[str, Any] | None:
    """The payload reporting the name an agent gave its session; ``None`` without visible text."""
    if not isinstance(title, str) or not title.strip():
        return None
    return cut_by_runner({"phase": SESSION_TITLE, "title": title}, title=MAX_SESSION_TITLE_CHARS)


def content_text(content: Any) -> str:
    """A message content's text, whether the CLI sent a string or content blocks."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        str(block.get("text") or "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    )


def _sent(text: str, limit: int) -> str:
    """``text`` as it reaches the runner, which keeps ``limit`` characters of it."""
    bound = sent_whole_chars(limit)
    return text if len(text) <= bound else text[:bound] + TRUNCATION_NOTICE


@dataclass(frozen=True)
class NormalizedEvent:
    """One event in the shape the control plane and UI understand."""

    event_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    #: When it happened: now, unless whoever read it from the CLI says when that was, or None that
    #: it is not known. Two events that say the same are equal whenever they happened.
    occurred_at: datetime | None = field(
        default_factory=lambda: datetime.now(UTC), compare=False, repr=False
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", bound_event_payload(self.payload))


#: How many tool names one ``init`` event may republish.
MAX_INIT_TOOLS = 200


def _harness_inventory(event: dict[str, Any]) -> dict[str, Any] | None:
    """What an ``init`` event says Claude Code started with, or ``None`` if it says nothing."""
    tools, tools_truncated = _reported_tool_names(event.get("tools"))
    servers = _reported_mcp_servers(event.get("mcp_servers"))
    mode = event.get("permissionMode")
    permission_mode = mode.strip() if isinstance(mode, str) else ""
    inventory: dict[str, Any] = {
        **({"tools": tools} if tools else {}),
        **({"tools_truncated": True} if tools_truncated else {}),
        **({"mcp_servers": servers} if servers else {}),
        **({"permission_mode": permission_mode} if permission_mode else {}),
    }
    return inventory or None


def _reported_tool_names(value: Any) -> tuple[list[str], bool]:
    """The distinct tool names an ``init`` event listed, and whether the bound cut them."""
    if not isinstance(value, list):
        return [], False
    names = dict.fromkeys(item.strip() for item in value if isinstance(item, str) and item.strip())
    return list(names)[:MAX_INIT_TOOLS], len(names) > MAX_INIT_TOOLS


def _reported_mcp_servers(value: Any) -> list[dict[str, Any]]:
    """The MCP servers an ``init`` event listed, each with the status it gave or ``None``."""
    if not isinstance(value, list):
        return []
    servers: dict[str, dict[str, Any]] = {}
    for item in value:
        name = item.get("name") if isinstance(item, dict) else None
        if isinstance(name, str) and name.strip():
            status = item.get("status")
            servers.setdefault(
                name.strip(),
                {"name": name.strip(), "status": status if isinstance(status, str) else None},
            )
    return list(servers.values())


def _payload_text(value: Any) -> str:
    """Render transcript content without silently losing its tail."""
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


#: Models one result may report a context window for.
MAX_REPORTED_CONTEXT_WINDOWS = 8


def _token_count(value: Any) -> int | None:
    """A non-negative whole token count, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():  # NaN, infinite, fraction
        return None
    if value < 0:
        return None
    return int(value)


def reported_compaction(
    *, trigger: Any, pre_tokens: Any = None, post_tokens: Any = None
) -> dict[str, Any]:
    """What a CLI said about one compaction; a size it did not give stays missing."""
    report: dict[str, Any] = {}
    if isinstance(trigger, str) and trigger.strip():
        report["trigger"] = trigger.strip()[:32]
    for key, value in (("pre_tokens", pre_tokens), ("post_tokens", post_tokens)):
        count = _token_count(value)
        if count is not None:
            report[key] = count
    return report


def reported_context_windows(model_usage: Any) -> dict[str, int] | None:
    """Each model's context window, as a Claude Code result's ``modelUsage`` reports it."""
    if not isinstance(model_usage, dict):
        return None
    windows: dict[str, int] = {}
    for model, usage in model_usage.items():
        if len(windows) >= MAX_REPORTED_CONTEXT_WINDOWS:
            break
        window = _token_count(usage.get("contextWindow")) if isinstance(usage, dict) else None
        if isinstance(model, str) and model and window:
            windows[model[:256]] = window
    return windows or None
