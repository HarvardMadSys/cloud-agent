r"""Parameters Postgres cannot take, refused before any route runs.

A parameter reaches a query as it was sent. Postgres refuses NUL in ``text``,
and asyncpg refuses an integer its column cannot hold, so either answered as
an unhandled 500 from whichever query met it first. This dependency runs ahead
of every route's own and answers both with a 422, in the shape FastAPI gives
any other invalid parameter: the one the ``^[^\x00]*$`` patterns a few
parameters carried already gave.

An integer is held to ``bigint``, the widest integer column there is. Which
parameters are integers is the route's own declaration: a search for twenty
digits is not one.

A JSON body is checked too when a person wrote it: on a route an owner or an
administrator calls, and on a route whose own class marks its body as a
person's. The account routes' class does, for sign-up, sign-in, recovery, the
waiting list, an account's own settings and the administrators' account pages,
signed in or not. Each account router sets that class for every route it
serves, so a route added there is checked without asking, and the class's 422
repeats no value, so a refused password is never echoed. Any string in the
body, a key included, holding NUL or half a surrogate pair is refused, and the
first such string, in the order the body is written, is the one reported.
Neither character means anything in what a person writes, and asyncpg cannot
send a surrogate at all. What hosts and sandboxes report is not refused here,
since refusing a report loses it: their models replace those characters
(``cloud_agent_shared.storable_text``).

A person's JSON body is also held to ``MAX_PERSON_BODY_ENTRIES`` keys and list
items in all, nested ones included. The same walk counts them, and stops at the
object or list that takes the count past the bound: everything after this check,
FastAPI's validation and the route included, takes time in proportion to them.
Such a body is refused as a whole, at ``body``, and none of it is repeated.
"""

from __future__ import annotations

import email.message
import re
from functools import cache
from typing import TYPE_CHECKING, Any, get_args

from fastapi import Request  # noqa: TC002 — FastAPI resolves annotations at runtime.
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import TypeAdapter, ValidationError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

BIGINT_MIN = -(2**63)
BIGINT_MAX = 2**63 - 1
#: The pattern a parameter refusing NUL declared, which a refusal here names.
NO_NUL_PATTERN = "^[^\\x00]*$"
#: Any decimal this long or shorter fits a ``bigint``, sign included.
_SHORT_DIGITS = 18
_INTEGER: TypeAdapter[int] = TypeAdapter(int)
_SURROGATE = re.compile("[\ud800-\udfff]")
#: The most keys and list items a person's JSON body may hold, nested ones
#: included. The longest list a person's route declares holds 1,024 items, and
#: the maps none bounds by count are keyed by setting, secret, server or MCP
#: capability: tens of keys, or hundreds. The exception is a body that names
#: every capability of an MCP server, since nothing yet bounds how many a
#: server lists: one that lists thousands can take such a body past the bound.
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
    """Whether a person writes ``route``'s body.

    Its own class says so by setting ``body_written_by_a_person`` itself, as the
    account routes' class does (``api/_local_auth.py``), or it authenticates an
    owner or an administrator. A subclass does not inherit the mark, so one that
    serves another kind of body is not refused by it.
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
    """Pydantic's own refusal of a string that is not Unicode text."""
    return {
        "type": "string_unicode",
        "loc": loc,
        "msg": "Input should be a valid string, unable to parse raw data as a unicode string",
        "input": value,
    }


def _too_many_entries() -> dict[str, Any]:
    """The refusal of a body holding more keys and list items than it may.

    It is located at the whole body, which it does not repeat.
    """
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


#: Where a walk stands in a JSON value: the key or index of its last step, and
#: where it took that step from, or ``None`` at the top.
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


def _strings(value: Any) -> Iterator[tuple[str, _Link]]:
    """Every string in a JSON value, object keys included, in the order it is written.

    A key comes before its value. Each string comes with a link to where it is,
    which ``_location`` spells out.

    Each object's keys and each list's items are counted as the walk reaches
    it. One that takes the count past ``MAX_PERSON_BODY_ENTRIES`` raises
    ``_TooManyEntries`` before any of its children is stacked.
    """
    pending: list[tuple[Any, _Link]] = [(value, None)]
    entries = 0
    while pending:
        item, at = pending.pop()
        if isinstance(item, str):
            yield item, at
        elif isinstance(item, dict):
            entries += len(item)
            if entries > MAX_PERSON_BODY_ENTRIES:
                raise _TooManyEntries
            # Stacked last first, so the first key comes off first, each before its value.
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
    """Whether FastAPI reads a body sent with this ``Content-Type`` as JSON.

    Its own rule (``fastapi.routing``), so the check reads exactly the bodies
    FastAPI parsed. This assumes FastAPI's strict default, under which a body
    with no type is not read as JSON (no route here turns it off), and that no
    route whose body this check reads takes a form.
    """
    if not content_type:
        return False
    message = email.message.Message()
    message["content-type"] = content_type
    if message.get_content_maintype() != "application":
        return False
    subtype = message.get_content_subtype()
    return subtype == "json" or subtype.endswith("+json")


async def _body_refusal(request: Request, route: object) -> dict[str, Any] | None:
    """The refusal for a person's JSON body, which FastAPI parsed before this runs.

    Only the first refusal the walk meets is reported, in the order the body is
    written: a string, or the object or list that takes the body past
    ``MAX_PERSON_BODY_ENTRIES`` keys and list items.

    Any other body is not read at all: nothing in it would be refused, and a
    runner's event batch, the body hosts send most often, is the largest.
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
        # A body that is not JSON after all, or nests deeper than it can be
        # read, is left to FastAPI, as it is without this check.
        return None
    try:
        for text, at in _strings(body):
            if "\x00" in text:
                return _holds_nul(("body", *_location(at)), text)
            # Whether a string is ASCII is known without reading it, and an
            # ASCII string holds no surrogate.
            if not text.isascii() and _SURROGATE.search(text):
                return _holds_surrogate(("body", *_location(at)), text)
    except _TooManyEntries:
        return _too_many_entries()
    return None


async def refuse_unstorable_parameters(request: Request) -> None:
    """Answer 422 for a parameter or a person's body that Postgres cannot take.

    A person's body holding more keys and list items than it may is refused too.
    """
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
