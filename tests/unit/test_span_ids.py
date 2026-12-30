"""The address of a span, which links carry."""

from __future__ import annotations

import pytest

from cloud_agent.domain.span_ids import read_span_id, span_id
from cloud_agent_shared.storable_fields import BIGINT_MAX, INTEGER_MAX


@pytest.mark.parametrize("numbers", [(1, 0), (17, 3), (BIGINT_MAX, INTEGER_MAX)])
def test_an_address_gives_its_numbers_back(numbers):
    assert read_span_id(span_id(*numbers)) == numbers


@pytest.mark.parametrize(
    "text",
    [
        "",
        "17",
        "17:",
        ":3",
        "0:3",
        "17:-1",
        "017:3",
        "17:03",
        " 17:3",
        "17:3\n",
        "17:3:4",
        # A digit of another script.
        "1\u0667:3",
        f"{BIGINT_MAX + 1}:3",
        f"17:{INTEGER_MAX + 1}",
    ],
)
def test_what_is_no_address_is_refused(text):
    """A number outside its column would make the query that takes it fail."""
    assert read_span_id(text) is None
