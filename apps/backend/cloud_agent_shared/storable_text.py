"""Reported text made storable: Postgres keeps neither NUL nor a surrogate.

Both turn up in ordinary output, so each such character becomes U+FFFD. Text
that names something cannot be repaired without naming something else, so
:func:`is_storable_json` says whether it can be kept as it is. ``jsonb`` and the
JSON the API writes refuse some numbers too: :func:`finite_json` replaces those.
"""

from __future__ import annotations

import json
import re
from typing import Any

REPLACEMENT_CHARACTER = "\ufffd"
#: How deep an iterative walk follows a value. ``json`` reads about 10,000
#: levels, so only one that contains itself nests deeper.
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
    """Whether every string in a JSON value, object keys included, is storable."""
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
    """A copy of a JSON value UTF-8 can encode: surrogates replaced, NUL kept."""
    return _replaced(value, _UNENCODABLE)


def finite_json(value: Any) -> Any:
    """``value``, parsed from JSON, with null for each number that JSON cannot write.

    Python reads ``NaN``, ``Infinity`` and ``1e999``, and a server written in Python
    sends the first two for a number it does not have.
    """
    try:
        json.dumps(value, allow_nan=False)
    except ValueError:
        return json.loads(json.dumps(value), parse_constant=lambda _number: None)
    return value


def _replaced(value: Any, characters: re.Pattern[str]) -> Any:
    """A copy of a JSON value with ``characters`` replaced in each string and object key.

    Workers choose how deep it nests, so what recursion cannot read is copied
    iteratively.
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
    """:func:`_replaced_recursively`'s copy; ValueError past :data:`MAX_WALK_DEPTH` levels."""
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
