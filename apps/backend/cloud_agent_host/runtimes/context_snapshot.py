"""What OpenCode's or Kilo's server lists for a turn's first request, as one bounded snapshot.

The image's bridge reads the server's message list and tool definitions over loopback as
soon as the turn's prompt is accepted, and reports only while that turn is active. Counts
are estimated from the text; a category the server does not expose is listed as not
exposed, never as zero. Entries carry a short preview, never whole content.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from cloud_agent_host.cli_events.normalized_event import _token_count
from cloud_agent_shared.text_tokens import ESTIMATE_BASIS, estimate_from_counts

SNAPSHOT_VERSION = 2
#: Entries one snapshot keeps; the largest are kept and the rest counted.
MAX_SNAPSHOT_ENTRIES = 300
#: Characters of each entry's preview.
PREVIEW_CHARS = 160
#: Characters of a label (a path, a tool or skill name).
LABEL_CHARS = 200

#: Canonical categories, in display order.
CATEGORIES: tuple[str, ...] = (
    "system_prompt",
    "tool_definitions",
    "mcp_tools",
    "instructions",
    "skills",
    "agents",
    "injected",
    "compaction_summary",
    "user_messages",
    "assistant",
    "reasoning",
    "tool_calls",
    "tool_results",
    "other",
)


def _count(value: Any) -> int:
    return _token_count(value) or 0


def _label(value: Any) -> str:
    return str(value or "")[:LABEL_CHARS]


def _preview(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= PREVIEW_CHARS else text[: PREVIEW_CHARS - 1] + "…"


def _entry(item: Mapping[str, Any]) -> dict[str, Any]:
    category = str(item.get("category"))
    entry: dict[str, Any] = {
        "category": category if category in CATEGORIES else "other",
        "label": _label(item.get("label")),
        "chars": _count(item.get("chars")),
        "tokens": estimate_from_counts(
            *(_count(item.get(key)) for key in ("ascii", "cjk", "other"))
        ),
        "token_basis": ESTIMATE_BASIS,
        "preview": _preview(str(item.get("preview") or "")),
    }
    ref = item.get("ref")
    if isinstance(ref, Mapping):
        entry["ref"] = {str(k)[:32]: str(v)[:256] for k, v in ref.items() if v}
    for flag in ("pruned", "synthetic", "is_error"):
        if item.get(flag) is True:
            entry[flag] = True
    return entry


def bridge_snapshot(context: Mapping[str, Any], *, runtime: str) -> dict[str, Any]:
    """Normalize the bridge's turn-start ``context`` report (OpenCode 1.18.9, Kilo 7.4.17)."""
    listed = context.get("entries")
    entries = [
        _entry(item)
        for item in (listed if isinstance(listed, list) else [])
        if isinstance(item, Mapping)
    ][:400]
    categories: dict[str, dict[str, Any]] = {
        "system_prompt": {"tokens": None, "exposed": False},
    }
    for entry in entries:
        total = categories.setdefault(
            entry["category"], {"tokens": 0, "chars": 0, "entries": 0, "exposed": True}
        )
        total["tokens"] += entry["tokens"]
        total["chars"] += entry["chars"]
        total["entries"] += 1
    kept = sorted(entries, key=lambda entry: -entry["tokens"])[:MAX_SNAPSHOT_ENTRIES]
    excluded = context.get("excluded")
    return {
        "v": SNAPSHOT_VERSION,
        "source": f"{runtime}_session_messages",
        "status": "ok",
        "token_basis": ESTIMATE_BASIS,
        "categories": [{"key": key, **categories[key]} for key in CATEGORIES if key in categories],
        "entries": kept,
        "entries_omitted": len(entries) - len(kept),
        "excluded": {
            key: _count(value)
            for key, value in (excluded.items() if isinstance(excluded, Mapping) else [])
        },
        "messages": _count(context.get("messages")),
        "provider": _label(context.get("provider")) or None,
        "observed": "turn_start",
    }


def bridge_report(value: Mapping[str, Any], *, runtime: str) -> dict[str, Any]:
    """The lifecycle payload for one bridge ``context`` line: a snapshot, or why not."""
    context = value.get("context")
    if isinstance(context, Mapping):
        snapshot = bridge_snapshot(context, runtime=runtime)
    else:
        snapshot = {
            "v": SNAPSHOT_VERSION,
            "source": f"{runtime}_session_messages",
            "status": str(value.get("status") or "unavailable")[:32],
        }
        detail = str(value.get("detail") or "")[:300]
        if detail:
            snapshot["detail"] = detail
    return {"phase": "context_snapshot", "snapshot": snapshot}
