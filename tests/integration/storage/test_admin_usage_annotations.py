"""Real Postgres reads the admin Usage page makes beside a selection."""

from __future__ import annotations

from datetime import date

import pytest
from tests.support.local_accounts import (
    LOCAL_SECRET,
    act,
    make_account,
)

from cloud_agent.accounts import config

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_A = "oconn_" + "a" * 32
_B = "oconn_" + "b" * 32


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def test_each_listed_account_reads_its_state_and_application(storage) -> None:
    working = await make_account(storage, "working@example.edu", admission="approved")
    suspended = await make_account(storage, "suspended@example.edu", admission="approved")
    await act(storage, suspended, "suspend")
    withdrawn = await make_account(storage, "withdrawn@example.edu", admission="approved")
    await act(storage, withdrawn, "revoke")
    waiting = await make_account(storage, "waiting@example.edu", admission="pending")

    states = await storage.admin_usage.account_states(
        [working, suspended, withdrawn, waiting, "not-an-account"]
    )

    # Suspending an account withdraws its access too.
    assert states == {
        working: ("active", "approved"),
        suspended: ("suspended", "revoked"),
        withdrawn: ("active", "revoked"),
        waiting: ("active", "pending"),
    }
    assert await storage.admin_usage.account_states([]) == {}


async def _record(storage, connection: str, user: str, model: str, day: date, cost: int, **kw):
    await storage.operator_models.record_operator_request(
        connection_id=connection,
        user_id=user,
        model=model,
        cost_microusd=cost,
        input_tokens=100,
        cache_read_tokens=0,
        cache_write_tokens=0,
        output_tokens=10,
        estimated=kw.get("estimated", False),
        day=day,
    )


async def _cost(storage, **changes):
    arguments = {
        "first_day": date(2026, 9, 8),
        "last_day": date(2026, 9, 10),
        "user_id": None,
        "model": None,
        "user_ids": [],
        "models": [],
        "by_day": False,
        **changes,
    }
    rows = await storage.admin_usage.provided_cost(**arguments)
    return {(row["level"], row["user_id"], row["model"]): row for row in rows}


async def test_provided_cost_sums_every_connection_over_whole_days(storage) -> None:
    await _record(storage, _A, "u1", "m1", date(2026, 9, 7), 7_000)
    await _record(storage, _A, "u1", "m1", date(2026, 9, 8), 1_000)
    await _record(storage, _A, "u1", "m1", date(2026, 9, 10), 2_000, estimated=True)
    await _record(storage, _B, "u2", "m2", date(2026, 9, 9), 500)
    await _record(storage, _A, "u2", "m1", date(2026, 9, 11), 9_000)

    rows = await _cost(storage, user_ids=["u1", "nobody"], models=["m2"])

    # The days before and after are not in it; both connections are.
    total = rows[("total", None, None)]
    assert (total["cost_microusd"], total["requests"], total["estimated_requests"]) == (3_500, 3, 1)
    # Only the ranked account and model that the relay recorded have a row.
    assert set(rows) == {("total", None, None), ("user", "u1", None), ("model", None, "m2")}
    assert rows[("user", "u1", None)]["cost_microusd"] == 3_000
    assert rows[("model", None, "m2")]["cost_microusd"] == 500


async def test_provided_cost_narrows_by_account_and_model(storage) -> None:
    await _record(storage, _A, "u1", "m1", date(2026, 9, 8), 1_000)
    await _record(storage, _B, "u2", "m2", date(2026, 9, 9), 500)
    await _record(storage, _B, "u2", "m1", date(2026, 9, 9), 250)

    mine = await _cost(storage, user_id="u2", user_ids=["u1", "u2"], models=["m1", "m2"])
    assert mine[("total", None, None)]["cost_microusd"] == 750
    assert ("user", "u1", None) not in mine
    assert mine[("model", None, "m1")]["cost_microusd"] == 250

    one = await _cost(storage, user_id="u2", model="m2")
    assert one[("total", None, None)]["cost_microusd"] == 500


async def test_provided_cost_with_nothing_recorded_is_one_zero_total(storage) -> None:
    rows = await _cost(storage, user_ids=["u1"], models=["m1"])
    assert list(rows) == [("total", None, None)]
    total = rows[("total", None, None)]
    assert (total["cost_microusd"], total["requests"], total["estimated_requests"]) == (0, 0, 0)


async def test_provided_cost_by_day_adds_up_to_the_total(storage) -> None:
    await _record(storage, _A, "u1", "m1", date(2026, 9, 7), 7_000)
    await _record(storage, _A, "u1", "m1", date(2026, 9, 8), 1_000)
    await _record(storage, _B, "u2", "m2", date(2026, 9, 8), 500)
    # A model without a price: its requests are recorded and cost nothing.
    await _record(storage, _A, "u2", "m3", date(2026, 9, 10), 0)
    await _record(storage, _A, "u2", "m3", date(2026, 9, 10), 0)
    window = {"first_day": date(2026, 9, 8), "last_day": date(2026, 9, 10)}

    async def days(**changes) -> list[tuple]:
        rows = await storage.admin_usage.provided_cost(
            **window,
            **{"user_id": None, "model": None, "by_day": True, **changes},
            user_ids=["u1"],
            models=["m2"],
        )
        total = next(row for row in rows if row["level"] == "total")
        found = [row for row in rows if row["level"] == "day"]
        assert sum(row["cost_microusd"] for row in found) == total["cost_microusd"]
        assert sum(row["requests"] for row in found) == total["requests"]
        return sorted((row["day"], row["cost_microusd"], row["requests"]) for row in found)

    # The day without a request has no row, and the one before the window is not in it.
    assert await days() == [(date(2026, 9, 8), 1_500, 2), (date(2026, 9, 10), 0, 2)]
    assert await days(user_id="u2") == [(date(2026, 9, 8), 500, 1), (date(2026, 9, 10), 0, 2)]
    assert await days(model="m1") == [(date(2026, 9, 8), 1_000, 1)]
