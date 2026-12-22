"""Fields of a CLI's line that hold a value of the wrong JSON type.

On a line that only reports, such a value is read as the malformed input it is
and the turn goes on. On one that may end the turn, or carry its answer, it
must fail the turn, which could otherwise wait for an end that has come, or
complete without its answer:

- a line whose kind is known and is not the turn's end fails the turn, which is
  read on to the end the CLI gives it, so the chat goes on;
- a line that may itself be the end, or a request the CLI waits on, fails the
  turn at once with :class:`~cloud_agent_host.driver_errors.UnreadableLine`,
  and the chat's context counts as lost: no later line need come.

A missing field is not a wrong type, nor is an unknown string. ``null`` reads
as missing where a CLI may write it for "none" (the ``OPTIONAL_`` types), but
not where it would hide an end, a request or the answer.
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
    """What is wrong with ``field``, if it holds none of ``types``; never names the value."""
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
