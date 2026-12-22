"""Token usage as the providers' various response formats report it."""

import logging
import math
from typing import Any

logger = logging.getLogger(__name__)

#: Token counts a usage block may carry: OpenAI, Anthropic and normalized names.
USAGE_COUNT_FIELDS = (
    "prompt_tokens",
    "completion_tokens",
    "reasoning_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


def _read_count(value: Any) -> int | None:
    """``value`` as a non-negative int, or None when it is not a readable count."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number: float = value
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return int(number)


def usage_count(value: Any, *, field: str = "token count") -> int:
    """Read one upstream token count; an unreadable one is logged and counts as 0."""
    if value is None:
        return 0
    count = _read_count(value)
    if count is None:
        logger.warning("Unreadable upstream %s %r; billed as 0", field, value)
        return 0
    return count


def sanitize_usage(usage: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of *usage* whose counts are all readable (see :func:`usage_count`).

    An unreadable ``total_tokens`` becomes None, never a number derived here, and
    a ``*_details`` field that is not an object is dropped.
    """
    clean = dict(usage)
    for field in USAGE_COUNT_FIELDS:
        if clean.get(field) is not None:
            clean[field] = usage_count(clean[field], field=field)
    total = clean.get("total_tokens")
    if total is not None:
        count = _read_count(total)
        if count is None:
            logger.warning("Unreadable upstream total_tokens %r; treated as not reported", total)
        clean["total_tokens"] = count
    for field in [name for name in clean if name.endswith("_details")]:
        if clean[field] is not None and not isinstance(clean[field], dict):
            logger.warning("Unreadable upstream usage %s %r; dropped", field, clean[field])
            del clean[field]
    return clean


def _first_int(mapping: Any, fields: tuple[str, ...], *, non_negative: bool = False) -> int | None:
    """The first of ``fields`` in ``mapping`` that reads as an int."""
    if not isinstance(mapping, dict):
        return None
    for field in fields:
        if field not in mapping or mapping[field] is None:
            continue
        try:
            value = int(mapping[field])
        except (TypeError, ValueError):
            continue
        if not non_negative or value >= 0:
            return value
    return None


def extract_reasoning_tokens(usage: dict[str, Any] | None) -> int | None:
    """Reasoning tokens from wherever the provider reports them, or None."""
    if not usage or not isinstance(usage, dict):
        return None
    for mapping, fields in (
        (usage, ("reasoning_tokens", "thoughts_token_count", "thinking_tokens")),
        (usage.get("completion_tokens_details"), ("reasoning_tokens", "thinking_tokens")),
        (
            usage.get("usage_metadata"),
            ("thoughts_token_count", "thinking_tokens", "reasoning_tokens"),
        ),
        (usage.get("prompt_tokens_details"), ("reasoning_tokens",)),
    ):
        found = _first_int(mapping, fields)
        if found is not None:
            return found
    return None


def extract_cache_tokens(usage: dict[str, Any] | None) -> tuple[int | None, int | None]:
    """The cache read and write tokens, each None when the provider reported nothing.

    A reported 0 is a miss, which is not the same.
    """
    if not usage or not isinstance(usage, dict):
        return None, None
    cache_read = _first_int(
        usage,
        (
            "cache_read_input_tokens",  # Anthropic
            "cached_tokens",  # SGLang, vLLM
            "cache_read_tokens",
            "prompt_cache_hit_tokens",  # DeepSeek
        ),
        non_negative=True,
    )
    if cache_read is None:
        cache_read = _nested_cache_read(usage)
    cache_write = _first_int(
        usage, ("cache_creation_input_tokens", "cache_write_tokens"), non_negative=True
    )
    return cache_read, cache_write


def _nested_cache_read(usage: dict[str, Any]) -> int | None:
    """Cache reads reported under a details object: OpenAI's and Azure's, or MiniMax's.

    A null details key says nothing: some servers send it on every request.
    """
    for details_field in ("prompt_tokens_details", "input_tokens_details", "input_token_details"):
        found = _first_int(
            usage.get(details_field),
            ("cached_tokens", "cache_read_tokens", "cache_hit_tokens"),
            non_negative=True,
        )
        if found is not None:
            return found
    return None


def normalize_usage(usage: dict[str, Any] | None) -> dict[str, Any] | None:
    """A sanitized copy of ``usage`` with reasoning and cache tokens at the top level."""
    if not usage or not isinstance(usage, dict):
        return None
    normalized = sanitize_usage(usage)
    cache_read, cache_write = extract_cache_tokens(normalized)
    for field, count in (
        ("reasoning_tokens", extract_reasoning_tokens(normalized)),
        ("cache_read_tokens", cache_read),
        ("cache_write_tokens", cache_write),
    ):
        if count is not None:
            normalized[field] = count
    return normalized
