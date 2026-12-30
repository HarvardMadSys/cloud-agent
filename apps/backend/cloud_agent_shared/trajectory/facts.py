"""The small typed values a span holds beside its times.

Their values can come from the sandbox, so a record keeps only what is named here and has the right
type (:func:`known_facts`). Everything that reads spans can then rely on both.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final, Literal, TypeGuard

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    type Check = Callable[[Any], bool]

#: What a span is one of.
type Kind = Literal[
    "attempt",
    "stage",
    "answer",
    "thinking",
    "text",
    "tool",
    "message",
    "request",
    "process",
    "event",
]

#: The largest whole number every reader of JSON keeps exact.
MAX_COUNT: Final = 2**53 - 1
#: Longer than any id, model, status or path worth filtering by. A longer text belongs in a
#: span's input or output.
MAX_NAME_CHARS: Final = 1024
#: The most spans one fact lists.
MAX_LISTED: Final = 1000
#: The longest text of a measurement that is one fact, about four times what they have.
MAX_MEASUREMENT_CHARS: Final = 4096


def is_count(value: Any) -> TypeGuard[int]:
    """Whether ``value`` is a whole number from 0 that JSON readers keep exact."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_COUNT


def is_integer(value: Any) -> TypeGuard[int]:
    """Whether ``value`` is a whole number, of either sign, that JSON readers keep exact."""
    return isinstance(value, int) and is_count(abs(value)) and not isinstance(value, bool)


def _flag(value: Any) -> bool:
    return isinstance(value, bool)


def is_name(value: Any) -> TypeGuard[str]:
    """Whether ``value`` is a short text that names something."""
    return isinstance(value, str) and 0 < len(value) <= MAX_NAME_CHARS


def _spans(value: Any) -> bool:
    return isinstance(value, list) and len(value) <= MAX_LISTED and all(map(is_count, value))


def _measurement(value: Any) -> bool:
    return isinstance(value, dict) and len(json.dumps(value)) <= MAX_MEASUREMENT_CHARS


#: The duration between the records of a span's start and end, once a measured one took its place.
READ_MS: Final = "read_ms"

#: Every fact by name, and what counts as one. A name means the same on every kind of span.
FACTS: Final[Mapping[str, Check]] = {
    # Tokens as the runtime reported them, on an answer, or on the attempt for a runtime that
    # reports a total. ``prompt_tokens`` is all the input, cached or not, and is there only if the
    # runtime's counts say it, which a 0 does not. ``input_tokens`` is what the runtime calls input,
    # which leaves out the cached part for Claude Code and has it for Codex.
    "prompt_tokens": is_count,
    "input_tokens": is_count,
    "output_tokens": is_count,
    "cache_read_tokens": is_count,
    "cache_write_tokens": is_count,
    "reasoning_tokens": is_count,
    # The attempt. Its own tokens take the place of those of its answers up to this number, and
    # the later ones add to them.
    "counted_through": is_count,
    # What the sandbox measured of the attempt's processes together, in a form of its own, which
    # ``cloud_agent_shared.turn_resources`` reads. Each newer one takes the place of the last.
    "member_window": _measurement,
    # What watched the attempt's processes, whether it saw all of them, how many of its events were
    # lost, and whether the list was cut.
    "process_observer": is_name,
    "process_observation_complete": _flag,
    "process_events_lost": is_count,
    "processes_truncated": _flag,
    # An answer. The attempt has the first and the last too, where the runtime tells them only once.
    "model": is_name,
    "stop_reason": is_name,
    "context_window": is_count,
    # The provider's id of its answer: on the answer, and on the request that brought it.
    "response_id": is_name,
    # Reasoning that is the model's own summary of it, and not the reasoning.
    "summary": _flag,
    # A text that was cut to size.
    "input_truncated": _flag,
    "output_truncated": _flag,
    # How long an output is that no record holds, and the tokens it is estimated to take.
    "output_chars": is_count,
    "output_estimate": is_count,
    # A tool call. ``call_id`` is the runtime's own id of it, by which questions and platform tools
    # name it, ``server`` the MCP server that has the tool, and ``status`` the runtime's own word
    # for how it went.
    "call_id": is_name,
    # Work that goes on after its call returned. ``task_id`` is the runtime's own id of it, on that
    # call and on what a later turn told of its end, and ``about_task`` the same id on a call that
    # reads the work or stops it.
    "task_id": is_name,
    "about_task": is_name,
    # A text or reasoning. The runtime's own id of it, by which its pieces find it.
    "block_id": is_name,
    "server": is_name,
    "status": is_name,
    # Below 0 where the runtime names the signal that ended it that way.
    "exit_code": is_integer,
    READ_MS: is_count,
    # It returned to the model after this long, and its work went on. ``returned_exact``: the sandbox
    # measured that time.
    "returned_ms": is_count,
    # The model took this long to write it: a call, before that started, or a text sent in pieces.
    "written_ms": is_count,
    "returned_exact": _flag,
    # What its processes used is not all: one ran during other calls too, or did not end.
    "process_resources_partial": _flag,
    # A request to a provider. ``prefix`` is the fingerprint of the system prompt and tools it was
    # sent with.
    "protocol": is_name,
    "status_code": is_count,
    "first_byte_ms": is_count,
    "request_bytes": is_count,
    "response_bytes": is_count,
    "provider_request_id": is_name,
    "prefix": is_name,
    # A process. ``calls`` are the tool calls it ran during, when that is not exactly one, and
    # ``executable`` is the path of its program.
    "pid": is_count,
    "ppid": is_count,
    "uid": is_count,
    "calls": _spans,
    "executable": is_name,
    # The startup of a turn. ``startup_path`` is what it had to do for a running agent, from
    # ``new_group`` to ``reuse_live``, and the others what it did to the container, the agent's
    # process and the workspace.
    "startup_path": is_name,
    "container_action": is_name,
    "resident_action": is_name,
    "workspace_action": is_name,
    # What the sandbox's kernel counted of a process, or of those that a tool call started.
    "cpu_usec": is_count,
    "mem_peak_bytes": is_count,
    "io_read_bytes": is_count,
    "io_write_bytes": is_count,
}


def known_facts(values: Mapping[str, Any]) -> dict[str, Any]:
    """Those of ``values`` that are facts."""
    return {name: value for name, value in values.items() if name in FACTS and FACTS[name](value)}
