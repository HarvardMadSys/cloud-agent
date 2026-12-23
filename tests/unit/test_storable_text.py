"""Whether text can be stored as it is: Postgres keeps neither NUL nor a surrogate.

``is_storable_json`` answers for text that is dropped rather than repaired, so
it has to agree with what the replacing helpers would change. ``finite_json``
replaces the numbers that neither ``jsonb`` nor JSON itself has.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from cloud_agent_shared.storable_text import (
    finite_json,
    is_storable_json,
    storable_json,
    storable_text,
)

_STORABLE: list[Any] = [
    "plain",
    "\U0001f680 a whole character beyond the basic plane",
    "\ufffd",
    {"key": ["value", 1, 2.5, True, None]},
    {1: "a key that is not a string"},
    42,
    None,
]

_UNSTORABLE: list[Any] = [
    "a\x00b",
    "a\ud800b",
    {"key\x00": "value"},
    {"key": "value\ud83d"},
    ["ok", ["deeper", "\x00"]],
    {"outer": {"inner": [{"leaf": "\udc00"}]}},
]


@pytest.mark.parametrize("value", _STORABLE)
def test_text_postgres_can_store_is_storable(value: Any) -> None:
    assert is_storable_json(value)


@pytest.mark.parametrize("value", _UNSTORABLE)
def test_a_nul_or_surrogate_anywhere_is_not_storable(value: Any) -> None:
    assert not is_storable_json(value)


def test_a_tuple_is_read_as_a_list() -> None:
    assert is_storable_json(("a", "b"))
    assert not is_storable_json(("a", "\x00"))


@pytest.mark.parametrize(("leaf", "storable"), [("\x00", False), ("plain", True)])
def test_any_depth_is_read(leaf: str, storable: bool) -> None:
    """The walk keeps its own stack, so Python's recursion limit does not bound the depth."""
    value: Any = leaf
    for _ in range(10_000):
        value = [value]
    assert is_storable_json(value) is storable


@pytest.mark.parametrize("value", _STORABLE + _UNSTORABLE)
def test_storable_means_the_replacing_helpers_change_nothing(value: Any) -> None:
    assert is_storable_json(value) == (storable_json(value) == value)
    if isinstance(value, str):
        assert is_storable_json(value) == (storable_text(value) == value)


def test_a_number_json_cannot_write_becomes_null() -> None:
    parsed = json.loads('{"a": NaN, "b": [Infinity, -Infinity, 1e999], "c": "NaN", "d": 1.5}')
    assert finite_json(parsed) == {"a": None, "b": [None, None, None], "c": "NaN", "d": 1.5}
    assert finite_json(float("inf")) is None


@pytest.mark.parametrize("value", _STORABLE + _UNSTORABLE)
def test_any_other_value_is_returned_as_it_is(value: Any) -> None:
    assert finite_json(value) is value
