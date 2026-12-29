"""What a model request sends ahead of the conversation, as the sandbox's request meter measured it.

Its texts are never stored: the meter counts them (``cloud_agent_shared.request_prefix``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.text_tokens import estimate_from_counts
from cloud_agent_shared.trajectory.facts import is_count, is_name

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence


@dataclass(frozen=True, slots=True, kw_only=True)
class RequestPrefix:
    """A system prompt and the tools offered with it."""

    fingerprint: str
    system_chars: int
    system_tokens: int
    system_parts: int
    tool_count: int
    tool_tokens: int
    #: The largest tool schemas, each its name, characters and tokens.
    tools: tuple[tuple[str, int, int], ...] = ()


def read_prefixes(told: Iterable[Any]) -> list[RequestPrefix]:
    """The different prefixes that ``request_prefix`` events tell of, in order."""
    found: dict[str, RequestPrefix] = {}
    for prefix in filter(None, map(_read_prefix, told)):
        found.setdefault(prefix.fingerprint, prefix)
    return list(found.values())


def main_prefix(prefixes: Sequence[RequestPrefix]) -> RequestPrefix | None:
    """The prefix of the conversation's own agent among those of an attempt, in order.

    It is the first that offers tools, else the first. Titles and summaries offer no tools, and a
    delegated agent's prefix comes later.
    """
    offering = (prefix for prefix in prefixes if prefix.tool_count)
    return next(offering, prefixes[0] if prefixes else None)


def _read_prefix(told: Any) -> RequestPrefix | None:
    if not isinstance(told, dict) or not is_name(told.get("fp")):
        return None
    system, tools = (_part(told.get(name)) for name in ("system", "tools"))
    sizes = [_size(part) for part in (system, tools)]
    if None in sizes:
        return None
    entries = told.get("entries")
    return RequestPrefix(
        fingerprint=told["fp"],
        system_chars=system["chars"],
        system_tokens=sizes[0] or 0,
        system_parts=_known(system.get("parts")),
        tool_count=_known(tools.get("count")),
        tool_tokens=sizes[1] or 0,
        tools=tuple(filter(None, map(_tool, entries if isinstance(entries, list) else ()))),
    )


def _part(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def _known(value: Any) -> int:
    return value if is_count(value) else 0


def _size(part: Mapping[str, Any]) -> int | None:
    """The estimate for a part whose characters are all counted."""
    chars, ascii_chars, cjk = (part.get(name) for name in ("chars", "ascii", "cjk"))
    if not (is_count(chars) and is_count(ascii_chars) and is_count(cjk)):
        return None
    return estimate_from_counts(ascii_chars, cjk, chars - ascii_chars - cjk)


def _tool(entry: Any) -> tuple[str, int, int] | None:
    """A tool's name and size from ``[name, characters, ASCII, CJK]``."""
    if not (isinstance(entry, list) and len(entry) == 4 and is_name(entry[0])):
        return None
    chars, ascii_chars, cjk = map(_known, entry[1:])
    return entry[0][:200], chars, estimate_from_counts(ascii_chars, cjk, chars - ascii_chars - cjk)
