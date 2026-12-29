"""The small typed values a span holds beside its times: which each kind has, and what it means.

A record may carry anything, and the log keeps it. A span holds only what is named here and has the
right type, because a record's values can come from the sandbox and a reader trusts a span's types.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    type Check = Callable[[Any], bool]

#: What a span is one of.
type Kind = Literal[
    "attempt", "answer", "thinking", "text", "tool", "message", "request", "process", "event"
]

#: The largest whole number every reader of JSON keeps exact.
MAX_COUNT: Final = 2**53 - 1
#: Longer than any id, model, status or path worth filtering by. A longer text belongs in a
#: span's input or output.
MAX_NAME_CHARS: Final = 1024


def is_count(value: Any) -> bool:
    """Whether ``value`` is a whole number from 0 that JSON readers keep exact."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_COUNT


def _flag(value: Any) -> bool:
    return isinstance(value, bool)


def is_name(value: Any) -> bool:
    """Whether ``value`` is a short text that names something."""
    return isinstance(value, str) and 0 < len(value) <= MAX_NAME_CHARS


def _spans(value: Any) -> bool:
    return isinstance(value, list) and all(map(is_count, value))


#: Tokens as the runtime reported them. ``input_tokens`` is what the runtime calls input, which
#: includes the cached part for Codex and leaves it out for Claude Code and pi.
_TOKENS: Final[dict[str, Check]] = {
    "input_tokens": is_count,
    "output_tokens": is_count,
    "cache_read_tokens": is_count,
    "cache_write_tokens": is_count,
    "reasoning_tokens": is_count,
}

#: What the sandbox's kernel counted.
_RESOURCES: Final[dict[str, Check]] = {
    "cpu_usec": is_count,
    "mem_peak_bytes": is_count,
    "io_read_bytes": is_count,
    "io_write_bytes": is_count,
}

#: The duration between the records of its start and its end, once a measured one took its place.
READ_MS: Final = "read_ms"

FACTS: Final[Mapping[Kind, Mapping[str, Check]]] = {
    "attempt": {**_TOKENS, **_RESOURCES},
    "answer": {
        **_TOKENS,
        "model": is_name,
        "stop_reason": is_name,
        # The provider's id of its answer. The request that brought it has the same.
        "response_id": is_name,
        "context_window": is_count,
    },
    # ``summary``: the model's own summary of its reasoning, and not the reasoning.
    "thinking": {"summary": _flag, "truncated": _flag},
    "text": {"truncated": _flag},
    "tool": {
        **_RESOURCES,
        READ_MS: is_count,
        # The runtime's own id of the call, by which questions and platform tools name it.
        "call_id": is_name,
        # The MCP server that has the tool.
        "server": is_name,
        "exit_code": is_count,
        # Its own word for how the call went.
        "status": is_name,
        # The call returned to the model after this long, and its work went on.
        "returned_ms": is_count,
        "input_truncated": _flag,
        "output_truncated": _flag,
    },
    "message": {"truncated": _flag},
    "request": {
        "protocol": is_name,
        "status_code": is_count,
        "first_byte_ms": is_count,
        "request_bytes": is_count,
        "response_bytes": is_count,
        "response_id": is_name,
        "provider_request_id": is_name,
        # The fingerprint of the system prompt and tools it was sent with.
        "prefix": is_name,
    },
    "process": {
        **_RESOURCES,
        "pid": is_count,
        "ppid": is_count,
        "uid": is_count,
        "exit_code": is_count,
        # The tool calls it ran during, when that is not exactly one.
        "calls": _spans,
    },
    "event": {**_TOKENS, "truncated": _flag},
}


def known_facts(kind: Kind, values: Mapping[str, Any]) -> dict[str, Any]:
    """Those of ``values`` that a span of this ``kind`` can hold."""
    checks = FACTS[kind]
    return {name: value for name, value in values.items() if name in checks and checks[name](value)}
