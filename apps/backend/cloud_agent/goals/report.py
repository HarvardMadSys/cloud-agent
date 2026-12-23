"""Reads a turn's self-reported goal outcome out of its final message.

The report is one fenced JSON block at the very end. The parse is strict: anything
unexpected is *invalid* and pauses the goal, never salvaged by guessing. What the
report says is a declaration; the platform never runs a command it names.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from cloud_agent.domain.goals import GoalReport, ParsedGoalReport
from cloud_agent.goals.models import MAX_REASON_CHARS

GOAL_REPORT_FENCE = "cloud-agent-goal-report"
_FENCE = f"```{GOAL_REPORT_FENCE}"
_BLANK_TO_LINE_END = re.compile(r"[^\S\n]*(?:\n|\Z)")

REPORT_VERSION = 1
MAX_EVIDENCE_ITEMS = 8
MAX_EVIDENCE_CHARS = 1000
MAX_REPORT_BYTES = 8 * 1024


def source_digest(text: str | None) -> str | None:
    """A short, stable name for the message a report was read out of."""
    if text is None:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def unavailable(detail: str | None = None) -> ParsedGoalReport:
    """A final message that could not be read, so no report can be attributed."""
    return ParsedGoalReport(result="unavailable", detail=detail)


def invalid(detail: str) -> ParsedGoalReport:
    """A report attempt the platform refuses."""
    return ParsedGoalReport(result="invalid", detail=detail)


def parse_goal_report(text: str | None) -> ParsedGoalReport:
    """Read the report block at the end of a turn's complete final message.

    ``None`` is a turn that said nothing, which is ``absent``. A caller that cannot
    prove the message is complete must call :func:`unavailable` instead.
    """
    # The fence makes a report attempt, not the protocol's name in prose.
    start = -1 if text is None else text.find(_FENCE)
    if text is None or start == -1:
        return ParsedGoalReport(result="absent")
    if text.find(_FENCE, start + len(_FENCE)) != -1:
        return invalid("duplicate_block")
    open_end = text.find("\n", start)
    # A fence with an info string is a different fence.
    if open_end == -1 or text[start:open_end].rstrip() != _FENCE:
        return invalid("unclosed_block")
    close = _closing_fence(text, open_end + 1)
    if close == -1:
        return invalid("unclosed_block")
    if text[close + 3 :].strip():
        return invalid("trailing_content")
    payload = text[open_end + 1 : close]
    if len(payload.encode("utf-8")) > MAX_REPORT_BYTES:
        return invalid("too_large")
    return _decode(payload)


def _closing_fence(text: str, search_from: int) -> int:
    """Where the closing fence starts, alone on its line, or ``-1``.

    Three backticks inside a JSON string do not end the block. Each fence reads only
    the blanks after it, so the scan stays linear however many there are.
    """
    index = text.find("```", search_from)
    while index != -1 and not _BLANK_TO_LINE_END.match(text, index + 3):
        index = text.find("```", index + 3)
    return index


def _decode(payload: str) -> ParsedGoalReport:
    """Turn the block's JSON into a report, or name exactly why it is not one."""
    try:
        document = json.loads(
            payload,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except _DuplicateKey as exc:
        return invalid(f"duplicate_key:{exc.key}")
    except ValueError:
        return invalid("malformed_json")
    if not isinstance(document, dict):
        return invalid("malformed_json")
    unknown = sorted(set(document) - {"version", "outcome", "reason", "evidence"})
    if unknown:
        return invalid(f"unknown_field:{unknown[0]}")
    missing = sorted({"version", "outcome", "reason"} - set(document))
    if missing:
        return invalid(f"missing_field:{missing[0]}")
    version = document["version"]
    if isinstance(version, bool) or version != REPORT_VERSION:
        return invalid("bad_version")
    outcome = document["outcome"]
    if outcome not in ("complete", "needs_input"):
        return invalid("bad_outcome")
    reason = document["reason"]
    if not isinstance(reason, str) or not reason.strip() or len(reason) > MAX_REASON_CHARS:
        return invalid("bad_reason")
    evidence = _evidence(document.get("evidence"))
    if evidence is None:
        return invalid("bad_evidence")
    return ParsedGoalReport(
        result="valid",
        report=GoalReport(
            outcome=outcome,
            reason=reason.strip(),
            evidence=tuple(evidence),
        ),
    )


def _evidence(value: Any) -> list[str] | None:
    """The optional evidence list, or ``None`` when it is not one."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_EVIDENCE_ITEMS:
        return None
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or len(item) > MAX_EVIDENCE_CHARS:
            return None
        items.append(item.strip())
    return items


class _DuplicateKey(ValueError):
    """Carries the duplicate's name out of the JSON hook."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise _DuplicateKey(key)
        seen[key] = value
    return seen


def _reject_constant(name: str) -> Any:
    """``NaN``/``Infinity`` are not JSON; Python's decoder accepts them anyway."""
    raise ValueError(name)


__all__ = [
    "GOAL_REPORT_FENCE",
    "MAX_EVIDENCE_CHARS",
    "MAX_EVIDENCE_ITEMS",
    "MAX_REPORT_BYTES",
    "REPORT_VERSION",
    "invalid",
    "parse_goal_report",
    "source_digest",
    "unavailable",
]
