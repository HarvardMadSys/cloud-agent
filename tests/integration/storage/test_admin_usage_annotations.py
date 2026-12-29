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
from cloud_agent.domain.operator_models import ModelPrices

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


async def test_provided_cost_counts_the_requests_no_price_is_known_for(storage) -> None:
    models = storage.operator_models
    listed = ["priced", "free", "unpriced", "removed"]
    for connection, name in ((_A, "Primary"), (_B, "Second")):
        await models.create_operator_connection(
            values={
                "id": connection,
                "name": name,
                "base_url": "https://models.example.edu/v1",
                # Each model is offered by one connection at a time.
                "models": listed if connection == _A else ["elsewhere"],
                "api_key_ciphertext": "ciphertext",
                "model_checks": {},
            }
        )
    paid = ModelPrices(input=3_000_000, output=15_000_000)
    # A price of nothing is a price. A context size alone is none.
    await models.set_operator_prices(
        connection_id=_A,
        prices={"priced": paid, "free": ModelPrices(input=0, output=0), "unpriced": None},
        context_lengths={"unpriced": 200_000},
    )
    await models.update_operator_connection(
        connection_id=_A, changes={"models": ["priced", "free", "unpriced"]}
    )
    first, second, third = (date(2026, 9, day) for day in (8, 9, 10))
    for model, day, cost in (
        ("priced", first, 1_000),
        ("unpriced", first, 0),
        ("unpriced", first, 0),
        ("unpriced", second, 0),
        ("priced", third, 0),
        ("free", third, 0),
        # Recorded at a price that the provider lists no more.
        ("unpriced", third, 700),
        # Its price went with it, so nobody can say whether it had one.
        ("removed", third, 0),
    ):
        await _record(storage, _A, "u1", model, day, cost)
    await _record(storage, _B, "u1", "elsewhere", third, 0)

    rows = await storage.admin_usage.provided_cost(
        first_day=first,
        last_day=third,
        user_id=None,
        model=None,
        user_ids=["u1"],
        models=["priced", "unpriced"],
        by_day=True,
    )
    counted = {
        (row["level"], row["model"] or row["day"]): (row["requests"], row["unpriced_requests"])
        for row in rows
    }
    assert counted == {
        ("total", None): (9, 4),
        ("user", None): (9, 4),
        ("model", "priced"): (2, 0),
        ("model", "unpriced"): (4, 3),
        ("day", first): (3, 2),
        ("day", second): (1, 1),
        ("day", third): (5, 1),
    }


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
