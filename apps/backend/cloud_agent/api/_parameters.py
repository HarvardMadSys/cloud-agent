r"""Parameters and bodies Postgres cannot take, refused with a 422 before any route runs.

Postgres refuses NUL in ``text`` and a number that is not finite in ``jsonb``, and asyncpg an
integer beyond ``bigint`` or half a surrogate pair, which would otherwise be a 500 from whichever
query met it first. JSON as Python reads it holds such numbers: ``NaN``, and ``1e999`` as infinity.

A JSON body is checked only when a person wrote it, and held to
``MAX_PERSON_BODY_ENTRIES`` keys and items, since everything after this check takes time
in proportion to them. A host's report is not refused here, since refusing a report
loses it: its models replace those characters (``cloud_agent_shared.storable_text``).
"""

from __future__ import annotations

import email.message
import math
import re
from functools import cache
from typing import TYPE_CHECKING, Annotated, Any, get_args

from fastapi import Request  # noqa: TC002 — FastAPI resolves annotations at runtime.
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import StringConstraints, TypeAdapter, ValidationError

from cloud_agent_shared.storable_fields import BIGINT_MAX, BIGINT_MIN, NO_NUL_PATTERN

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: What makes a resend the same request. A blank header is a client's mistake, not a key.
IdempotencyKey = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)
]
#: Any decimal this long or shorter fits a ``bigint``, sign included.
_SHORT_DIGITS = 18
_INTEGER: TypeAdapter[int] = TypeAdapter(int)
_SURROGATE = re.compile("[\ud800-\udfff]")
#: Far above what any person's route takes, except a body naming every capability of an
#: MCP server that lists thousands.
MAX_PERSON_BODY_ENTRIES = 10_000


def _reads_integer(annotation: Any) -> bool:
    """Whether FastAPI reads a parameter with this annotation as an integer."""
    if isinstance(annotation, type):
        return issubclass(annotation, int) and annotation is not bool
    return any(_reads_integer(argument) for argument in get_args(annotation))


def _integer_parameters(route: object) -> set[tuple[str, str]]:
    """The ``(location, name)`` of each path and query integer ``route`` reads."""
    found: set[tuple[str, str]] = set()
    pending = [route.dependant] if isinstance(route, APIRoute) else []
    while pending:
        dependant = pending.pop()
        for location, fields in (
            ("path", dependant.path_params),
            ("query", dependant.query_params),
        ):
            found.update(
                (location, field.alias)
                for field in fields
                if _reads_integer(field.field_info.annotation)
            )
        pending.extend(dependant.dependencies)
    return found


@cache
def _people() -> frozenset[Callable[..., Any]]:
    """The dependencies that authenticate whoever writes a body by hand."""
    from cloud_agent.api._owner_auth import authenticate_agent_owner
    from cloud_agent.api.deps import verify_admin_access

    return frozenset({authenticate_agent_owner, verify_admin_access})


def _written_by_a_person(route: object) -> bool:
    """Whether ``route``'s own class says a person writes its body, or it admits one.

    A subclass does not inherit the mark.
    """
    if vars(type(route)).get("body_written_by_a_person") is True:
        return True
    pending = [route.dependant] if isinstance(route, APIRoute) else []
    while pending:
        dependant = pending.pop()
        if any(dependant.call is person for person in _people()):
            return True
        pending.extend(dependant.dependencies)
    return False


def _too_wide(value: str) -> int | None:
    """The integer ``value`` reads as, when a ``bigint`` cannot hold it."""
    if len(value) <= _SHORT_DIGITS:
        return None
    try:
        number = _INTEGER.validate_python(value)
    except ValidationError:
        return None
    return None if BIGINT_MIN <= number <= BIGINT_MAX else number


def _holds_nul(loc: tuple[str | int, ...], value: str) -> dict[str, Any]:
    return {
        "type": "string_pattern_mismatch",
        "loc": loc,
        "msg": f"String should match pattern '{NO_NUL_PATTERN}'",
        "input": value,
        "ctx": {"pattern": NO_NUL_PATTERN},
    }


def _holds_surrogate(loc: tuple[str | int, ...], value: str) -> dict[str, Any]:
    return {
        "type": "string_unicode",
        "loc": loc,
        "msg": "Input should be a valid string, unable to parse raw data as a unicode string",
        "input": value,
    }


def _not_finite(loc: tuple[str | int, ...]) -> dict[str, Any]:
    # Without the number, which a JSON answer cannot hold either.
    return {
        "type": "finite_number",
        "loc": loc,
        "msg": "Input should be a finite number",
    }


def _too_many_entries() -> dict[str, Any]:
    return {
        "type": "too_long",
        "loc": ("body",),
        "msg": f"Body should hold at most {MAX_PERSON_BODY_ENTRIES:,} keys and list items in all",
    }


def _out_of_range(loc: tuple[str | int, ...], value: str, number: int) -> dict[str, Any]:
    bound, word, key = (
        (BIGINT_MAX, "less", "le") if number > BIGINT_MAX else (BIGINT_MIN, "greater", "ge")
    )
    return {
        "type": f"{word}_than_equal",
        "loc": loc,
        "msg": f"Input should be {word} than or equal to {bound}",
        "input": value,
        "ctx": {key: bound},
    }


#: Where a walk stands: its last step, and where it took that step from.
_Link = tuple[str | int, Any] | None


def _location(at: _Link) -> tuple[str | int, ...]:
    """The steps from the top of a JSON value to where ``at`` stands."""
    steps: list[str | int] = []
    while at is not None:
        step, at = at
        steps.append(step)
    steps.reverse()
    return tuple(steps)


class _TooManyEntries(Exception):
    """A JSON value holding more than ``MAX_PERSON_BODY_ENTRIES`` keys and list items."""


def _scalars(value: Any) -> Iterator[tuple[str | float, _Link]]:
    """Every string, keys included, and float in a JSON value, in the order it is written."""
    pending: list[tuple[Any, _Link]] = [(value, None)]
    entries = 0
    while pending:
        item, at = pending.pop()
        if isinstance(item, (str, float)):
            yield item, at
        elif isinstance(item, dict):
            entries += len(item)
            if entries > MAX_PERSON_BODY_ENTRIES:
                raise _TooManyEntries
            # Stacked last first, so each key comes off before its value.
            for key, child in reversed(item.items()):
                here = (key, at)
                pending.append((child, here))
                if isinstance(key, str):
                    pending.append((key, here))
        elif isinstance(item, list):
            entries += len(item)
            if entries > MAX_PERSON_BODY_ENTRIES:
                raise _TooManyEntries
            pending.extend((item[index], (index, at)) for index in range(len(item) - 1, -1, -1))


def _read_as_json(content_type: str) -> bool:
    """Whether FastAPI reads a body sent with this ``Content-Type`` as JSON, by its own rule."""
    if not content_type:
        return False
    message = email.message.Message()
    message["content-type"] = content_type
    if message.get_content_maintype() != "application":
        return False
    subtype = message.get_content_subtype()
    return subtype == "json" or subtype.endswith("+json")


async def _body_refusal(request: Request, route: object) -> dict[str, Any] | None:
    """The first refusal of a person's JSON body, in the order it is written.

    Any other body is not read at all: a runner's event batch is the largest.
    """
    if not isinstance(route, APIRoute) or route.body_field is None:
        return None
    if not _written_by_a_person(route):
        return None
    if not _read_as_json(request.headers.get("content-type", "")):
        return None
    if not await request.body():
        return None
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        # Not JSON after all, or nested too deep to read: left to FastAPI.
        return None
    try:
        for item, at in _scalars(body):
            if isinstance(item, float):
                if not math.isfinite(item):
                    return _not_finite(("body", *_location(at)))
            elif "\x00" in item:
                return _holds_nul(("body", *_location(at)), item)
            # ``isascii`` is known without reading the string.
            elif not item.isascii() and _SURROGATE.search(item):
                return _holds_surrogate(("body", *_location(at)), item)
    except _TooManyEntries:
        return _too_many_entries()
    return None


async def refuse_unstorable_parameters(request: Request) -> None:
    """Answer 422 for a parameter or a person's body that Postgres cannot take."""
    route = request.scope.get("route")
    errors: list[dict[str, Any]] = []
    integers: set[tuple[str, str]] | None = None
    parameters = [
        *(("path", name, value) for name, value in request.path_params.items()),
        *(("query", name, value) for name, value in request.query_params.multi_items()),
    ]
    for location, name, value in parameters:
        if not isinstance(value, str):
            continue
        if "\x00" in value:
            errors.append(_holds_nul((location, name), value))
        elif (number := _too_wide(value)) is not None:
            if integers is None:
                integers = _integer_parameters(route)
            if (location, name) in integers:
                errors.append(_out_of_range((location, name), value, number))
    if (refusal := await _body_refusal(request, route)) is not None:
        errors.append(refusal)
    if errors:
        raise RequestValidationError(errors)
