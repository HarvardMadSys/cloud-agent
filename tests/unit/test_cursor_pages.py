"""Pages of a list that is sorted in memory."""

from __future__ import annotations

import pytest

from cloud_agent.domain.cursors import PlaceCursor, encode_cursor, page_of


def _page(items, cursor=None, *, scope="s"):
    return page_of(items, place=lambda item: item, cursor=cursor, limit=2, scope=scope)


def test_the_pages_have_every_item_once_and_in_order():
    items = [(3, "c"), (1, "b"), (1, "a"), (2, "d"), (0, "e")]
    walked, cursor = [], None
    while True:
        page, cursor = _page(items, cursor)
        walked += page
        if cursor is None:
            break
    assert walked == sorted(items)


def test_a_full_last_page_has_no_next_one():
    assert _page([(1,), (2,)]) == ([(1,), (2,)], None)
    assert _page([]) == ([], None)


def test_a_page_goes_on_from_its_place_when_items_came_and_went():
    _, cursor = _page([(2,), (4,), (6,)])
    assert _page([(1,), (2,), (5,), (6,)], cursor) == ([(5,), (6,)], None)


@pytest.mark.parametrize(
    "cursor",
    [
        "no cursor",
        encode_cursor(PlaceCursor(scope="another", place=(1,))),
        encode_cursor(PlaceCursor(scope="s", place=("a",))),
    ],
)
def test_the_cursor_of_another_list_is_refused(cursor):
    with pytest.raises(ValueError, match=r"^Invalid"):
        _page([(1,), (2,)], cursor)
