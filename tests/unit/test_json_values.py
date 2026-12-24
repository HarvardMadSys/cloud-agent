"""The values of a JSON text are counted without decoding it."""

from __future__ import annotations

import json

import pytest

from cloud_agent_shared.json_values import count_values


@pytest.mark.parametrize(
    ("document", "values"),
    [
        (7, 1),
        ("text", 1),
        ([1, 2.5, None, True], 5),
        ({"a": 1, "b": [2, {"c": "x"}]}, 6),
        # Marks, quotes and backslashes in names and strings belong to the text.
        ({"[,{": "[{,", "b": ',"['}, 3),
        (["\\", '\\"', '"[,', "\\\\", '\\\\"{'], 6),
        (["é", "\U0001f600,", "\ud800["], 4),
    ],
)
def test_values_are_counted_and_the_marks_inside_strings_are_not(document, values):
    for ascii_only in (True, False):
        for indent in (None, 2):
            text = json.dumps(document, ensure_ascii=ascii_only, indent=indent)
            assert count_values(text) == values


def test_an_empty_container_counts_twice():
    assert count_values("[]") == 2
    assert count_values('{"a":[],"b":{}}') == 3 + 2


def test_a_text_of_very_many_strings_is_counted_by_them():
    """Half of them may be names, so the count is never above the number of values."""
    pairs = json.dumps({str(index): "x" for index in range(300_000)})
    assert count_values(pairs) == 1 + 300_000
    assert count_values(json.dumps(["x"] * 500_001)) == 1 + 250_000
