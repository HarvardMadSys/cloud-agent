"""Reported text made storable: Postgres keeps neither NUL nor a surrogate.

``text`` and ``jsonb`` refuse NUL, and a surrogate code point is not UTF-8, so
asyncpg cannot send one and neither can a JSON encoder that writes UTF-8 --
httpx's included. Both turn up in ordinary output: NUL from a tool that prints
binary or NUL-separated data, an unpaired surrogate from a CLI that cuts a
string between the two halves of a pair, or from a file name that is not UTF-8.

What a turn reports is kept rather than refused, so each such character becomes
U+FFFD, the character a UTF-8 decoder puts where it could not read a byte. An
answer that only repeats what it was sent needs less: :func:`encodable_json`
replaces the surrogates alone. Text that names something cannot be repaired
without naming something else, so :func:`is_storable_json` says whether it can
be kept as it is.
"""

from __future__ import annotations

import re
from typing import Any

REPLACEMENT_CHARACTER = "\ufffd"
#: How many levels of objects and arrays a value may nest for a walk that keeps
#: its own stack to follow it. ``json`` reads about 10,000, so only a value that
#: contains itself, which no parser makes, nests deeper: the walk refuses it
#: rather than never ending.
MAX_WALK_DEPTH = 100_000
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")
_UNENCODABLE = re.compile("[\ud800-\udfff]")
_ARRAYS = (list, tuple)


def storable_text(value: str) -> str:
    """``value`` with each NUL and surrogate code point replaced by U+FFFD."""
    return _UNSTORABLE.sub(REPLACEMENT_CHARACTER, value)


def storable_json(value: Any) -> Any:
    """A copy of a JSON value whose strings, object keys included, are storable."""
    return _replaced(value, _UNSTORABLE)


def is_storable_json(value: Any) -> bool:
    """Whether every string in a JSON value, object keys included, is storable.

    For text that is dropped rather than repaired, such as an identifier, which
    :func:`storable_json` would turn into a different one. JSON values only: the
    walk keeps its own stack instead of recursing, so it reads any depth, and a
    structure that contains itself would never end it.
    """
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if _UNSTORABLE.search(item):
                return False
        elif isinstance(item, dict):
            for key, child in item.items():
                if isinstance(key, str) and _UNSTORABLE.search(key):
                    return False
                pending.append(child)
        elif isinstance(item, list | tuple):
            pending.extend(item)
    return True


def encodable_json(value: Any) -> Any:
    """A copy of a JSON value UTF-8 can encode: surrogates replaced, NUL kept.

    For an answer that repeats its request, such as a validation error: it is
    not stored, and a NUL it keeps still shows what was refused.
    """
    return _replaced(value, _UNENCODABLE)


def _replaced(value: Any, characters: re.Pattern[str]) -> Any:
    """A copy of a JSON value with ``characters`` replaced in each string and object key.

    Hosts and sandboxes choose how deep what they report nests. The recursive
    walk is the fast one, and a value nested past the frames it gets is copied
    by :func:`_replaced_iteratively` instead, which reads any depth a parser
    does.
    """
    try:
        return _replaced_recursively(value, characters)
    except RecursionError:
        return _replaced_iteratively(value, characters)


def _replaced_recursively(value: Any, characters: re.Pattern[str]) -> Any:
    if isinstance(value, str):
        return characters.sub(REPLACEMENT_CHARACTER, value)
    if isinstance(value, dict):
        return {
            _replaced_recursively(key, characters) if isinstance(key, str) else key: (
                _replaced_recursively(item, characters)
            )
            for key, item in value.items()
        }
    if isinstance(value, _ARRAYS):
        return [_replaced_recursively(item, characters) for item in value]
    return value


def _replaced_iteratively(value: Any, characters: re.Pattern[str]) -> Any:
    """:func:`_replaced_recursively`'s copy, made with a stack of its own.

    Each container is copied empty and filled from the stack, so the copy is
    the one the recursive walk makes: a tuple becomes a list, and keys that
    become equal keep the first one's place and the last one's value. A value
    nested past :data:`MAX_WALK_DEPTH` levels raises ValueError.
    """
    pending: list[tuple[Any, dict[Any, Any] | list[Any], int]] = []

    def copied(item: Any, depth: int) -> Any:
        copy: dict[Any, Any] | list[Any]
        if isinstance(item, str):
            return characters.sub(REPLACEMENT_CHARACTER, item)
        if isinstance(item, dict):
            copy = {}
        elif isinstance(item, _ARRAYS):
            copy = []
        else:
            return item
        if depth > MAX_WALK_DEPTH:
            raise ValueError(f"a JSON value nested deeper than {MAX_WALK_DEPTH} levels")
        pending.append((item, copy, depth))
        return copy

    result = copied(value, 1)
    while pending:
        source, copy, depth = pending.pop()
        if isinstance(copy, dict):
            for key, item in source.items():
                copy[copied(key, depth) if isinstance(key, str) else key] = copied(item, depth + 1)
        else:
            copy.extend(copied(item, depth + 1) for item in source)
    return result
