"""``storable_json`` and ``encodable_json`` copy any JSON value a parser reads.

They walk a value recursively, and one nested past the frames that walk gets
with a stack of their own, since a host or sandbox chooses how deep what it
reports nests. The recursive walk they had is kept below, verbatim apart from
its name, as the oracle: seeded random values -- strings and keys holding NUL,
unpaired and paired surrogates, keys that become equal once replaced, tuples,
keys that are not strings, every scalar type -- must be copied exactly as it
copied them, by either walk, and a value nested far past Python's recursion
limit is copied as well.
"""

from __future__ import annotations

import random
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_shared import storable_text
from cloud_agent_shared.storable_text import REPLACEMENT_CHARACTER, encodable_json, storable_json

if TYPE_CHECKING:
    import re


def _recursive_replaced(value: Any, characters: re.Pattern[str]) -> Any:
    if isinstance(value, str):
        return characters.sub(REPLACEMENT_CHARACTER, value)
    if isinstance(value, dict):
        return {
            _recursive_replaced(key, characters) if isinstance(key, str) else key: (
                _recursive_replaced(item, characters)
            )
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_recursive_replaced(item, characters) for item in value]
    return value


_ATOMS = ("a", "key", " ", "\x00", "\ud83d", "\ude00", "😀", "界", "�", '"', "\\")
#: Keys that collide once replaced, and keys that are not strings at all.
_KEYS = ("a\x00", "a\ud800", "a�", 7, None, 2.5, True)


def _text(rng: random.Random) -> str:
    return "".join(rng.choice(_ATOMS) for _ in range(rng.randint(0, 4)))


def _value(rng: random.Random, depth: int = 0) -> Any:
    kind = rng.randrange(9 if depth < 7 else 6)
    if kind == 0:
        return rng.choice((None, True, False))
    if kind == 1:
        return rng.randint(-(10**12), 10**12)
    if kind == 2:
        return rng.uniform(-1e6, 1e6)
    if kind in (3, 4, 5):
        return _text(rng)
    if kind == 6:
        return [_value(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    if kind == 7:
        return tuple(_value(rng, depth + 1) for _ in range(rng.randint(0, 3)))
    return {
        (_text(rng) if rng.random() < 0.7 else rng.choice(_KEYS)): _value(rng, depth + 1)
        for _ in range(rng.randint(0, 4))
    }


@pytest.mark.parametrize("seed", range(2))
@pytest.mark.parametrize(
    ("replace", "characters"),
    [
        (storable_json, storable_text._UNSTORABLE),
        (encodable_json, storable_text._UNENCODABLE),
        (
            partial(storable_text._replaced_iteratively, characters=storable_text._UNSTORABLE),
            storable_text._UNSTORABLE,
        ),
        (
            partial(storable_text._replaced_iteratively, characters=storable_text._UNENCODABLE),
            storable_text._UNENCODABLE,
        ),
    ],
    ids=["storable_json", "encodable_json", "storable-own-stack", "encodable-own-stack"],
)
def test_random_values_are_copied_exactly_as_the_recursive_walk_copied_them(
    seed, replace, characters
):
    rng = random.Random(seed)
    for _ in range(2500):
        value = _value(rng)
        # The repr tells a tuple from a list, True from 1 and one key order
        # from another, which equality alone does not.
        assert repr(replace(value)) == repr(_recursive_replaced(value, characters)), value


@pytest.mark.parametrize("replace", [storable_json, encodable_json])
def test_a_value_that_contains_itself_is_refused_rather_than_walked_forever(replace):
    cyclic: list[Any] = ["\x00"]
    cyclic.append({"again": cyclic})

    with pytest.raises(ValueError, match="nested deeper than"):
        replace(cyclic)


@pytest.mark.parametrize(
    ("replace", "leaf"),
    [(storable_json, "��"), (encodable_json, "\x00�")],
    ids=["storable_json", "encodable_json"],
)
def test_a_value_nested_far_past_the_recursion_limit_is_copied(replace, leaf):
    depth = 100_000
    value: Any = "\x00\ud83d"
    for level in range(depth):
        value = [value] if level % 2 else {"k\ud83d": value}

    copy = replace(value)

    for level in reversed(range(depth)):
        if level % 2:
            assert type(copy) is list
            assert len(copy) == 1
            copy = copy[0]
        else:
            assert list(copy) == ["k�"]
            copy = copy["k�"]
    assert copy == leaf
