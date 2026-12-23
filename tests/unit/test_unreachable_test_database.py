"""Without PostgreSQL, a database test skips, except in the tier that exists to run it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.support import db


def _request(markexpr: str, *, marked: bool = True) -> SimpleNamespace:
    """What the fixtures read of a test's request: the run's marker expression, its markers."""
    return SimpleNamespace(
        config=SimpleNamespace(getoption=lambda name, default=None: markexpr),
        node=SimpleNamespace(get_closest_marker=lambda name: object() if marked else None),
    )


@pytest.mark.parametrize(
    ("markexpr", "marked", "selected"),
    [
        ("dbtest", True, True),
        ("dbtest and not slow", True, True),
        ("", True, False),
        ("not external", True, False),
        ("dbtest", False, False),
    ],
)
def test_the_tier_is_selected_when_the_run_chose_it_by_marker(markexpr, marked, selected):
    assert db.dbtest_tier_selected(_request(markexpr, marked=marked)) is selected


async def test_an_unreachable_database_fails_a_dbtest_run_and_skips_any_other(monkeypatch):
    async def unreachable(**_: object) -> None:
        raise OSError("connection refused")

    monkeypatch.setattr(db.asyncpg, "create_pool", unreachable)

    with pytest.raises(pytest.fail.Exception, match="required for the dbtest tier"):
        async with db.emptied_database(_request("dbtest")):
            pass
    with pytest.raises(pytest.skip.Exception, match="PostgreSQL not available"):
        async with db.emptied_database(_request("")):
            pass
