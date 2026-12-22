"""Fields of a CLI's line that hold a value of the wrong JSON type.

On a line that only reports, such a value is read as the malformed input it is
and the turn goes on. On one that may end the turn, or carry its answer, it
must fail the turn: read as absent, it could leave the turn waiting for an end
that has come, or complete it without its answer. There are two ways to fail:

- The line's kind is known and is not the turn's end: the turn is failed and
  read on to the end the CLI gives it. The process and its history are then
  as after any turn the CLI ends in failure, so the chat goes on.
- The line may itself be the turn's end, or a request the CLI waits on. No
  later line need come, and nothing says whether the CLI is still working, so
  :class:`~cloud_agent_host.driver_errors.UnreadableLine` fails the turn at
  once, and the chat's context counts as lost.

A missing field is not a wrong type, nor is an unknown string: a newer CLI may
send either, and each keeps its own meaning. ``null`` reads as a missing field
where a CLI may write it for "none" (the ``OPTIONAL_`` types). It is a wrong
type where it would hide an end, a request or the answer: in a line's kind, in
the id that says whose end it is, and in the answer's own text.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent_host.driver_errors import UnreadableLine

if TYPE_CHECKING:
    from collections.abc import Mapping

_JSON_NAMES = {
    bool: "a boolean",
    dict: "an object",
    float: "a number",
    int: "a number",
    list: "a list",
    str: "text",
    type(None): "null",
}

OPTIONAL_TEXT = (str, type(None))
OPTIONAL_FLAG = (bool, type(None))
OPTIONAL_LIST = (list, type(None))
OPTIONAL_OBJECT = (dict, type(None))


def unreadable(value: Mapping[str, Any], field: str, *types: type) -> str | None:
    """What is wrong with ``field``, if ``value`` holds one of none of ``types``.

    Names the field and the type it holds, never the value.
    """
    if field not in value or type(value[field]) in types:
        return None
    return f"its {field!r} is {_JSON_NAMES.get(type(value[field]), 'of an unknown type')}"


def require(value: Mapping[str, Any], field: str, *types: type) -> None:
    """Fail the turn at once if ``value`` holds a ``field`` of none of ``types``."""
    problem = unreadable(value, field, *types)
    if problem is not None:
        raise UnreadableLine(unreadable_text(problem))


def unreadable_text(problem: str) -> str:
    """What the owner reads of a line that failed the turn."""
    return f"a line the agent CLI sent could not be read: {problem}"


__all__ = [
    "OPTIONAL_FLAG",
    "OPTIONAL_LIST",
    "OPTIONAL_OBJECT",
    "OPTIONAL_TEXT",
    "require",
    "unreadable",
    "unreadable_text",
]
