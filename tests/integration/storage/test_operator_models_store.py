"""Provided model connections, their prices and the model relay's fence, against a real database.

Only Postgres can show the two things that matter here: that what requests
used adds up when they end together, and that a provided connection's
placeholder resolves only for the residency bound to it while its turn runs.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.support.agent_jobs import reserve_shared_chat as _reserve_shared_chat
from tests.support.lock_gate import run_from_one_lock
from tests.support.model_connections import OTHER_OWNER_ID, OWNER_ID, admit_owner

from cloud_agent.domain.model_connections import (
    ModelConnectionConflict,
    ModelConnectionModelTaken,
    model_paths,
)
from cloud_agent.domain.operator_models import ModelPrices
from cloud_agent.domain.residency import EndedResidencies
from cloud_agent.storage.repositories.model_connections import PostgresModelConnectionRepository
from cloud_agent.storage.repositories.operator_models import PostgresOperatorModelRepository

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ID = "oconn_" + "a" * 32
_SUPPORTED = {"protocols": {"chat_completions": {"status": "supported"}}}
#: $2.80 in, $8.80 out and $0.80 for cached input per million tokens.
_PRICES = ModelPrices(input=2_800_000, output=8_800_000, cache_read=800_000)


@pytest_asyncio.fixture
async def models(credential_db):
    """The capability under test."""
    return PostgresOperatorModelRepository(credential_db)


async def _create(
    models: PostgresOperatorModelRepository,
    *,
    connection_id: str = _ID,
    name: str = "Provider",
    listed: tuple[str, ...] = ("m1", "m2"),
) -> dict[str, Any]:
    return await models.create_operator_connection(
        values={
            "id": connection_id,
            "name": name,
            "base_url": "https://provider.example/v1",
            "models": list(listed),
            "api_key_ciphertext": "ciphertext",
            "model_checks": dict.fromkeys(listed, _SUPPORTED),
        }
    )


async def _enabled(models: PostgresOperatorModelRepository) -> dict[str, Any]:
    """An enabled connection with both models priced, as their listing gave them."""
    await _create(models)
    await models.set_operator_prices(connection_id=_ID, prices={"m1": _PRICES, "m2": _PRICES})
    row = await models.update_operator_connection(connection_id=_ID, changes={"enabled": True})
    assert row is not None and row["enabled"]
    return row


async def _record(
    models: PostgresOperatorModelRepository,
    *,
    user: str = "user-1",
    model: str = "m1",
    cost: int = 1_000,
    estimated: bool = False,
    day: date | None = None,
) -> None:
    """One served request of 100 input tokens (60 of them cached) and 10 output tokens."""
    await models.record_operator_request(
        connection_id=_ID,
        user_id=user,
        model=model,
        cost_microusd=cost,
        input_tokens=100,
        cache_read_tokens=60,
        cache_write_tokens=0,
        output_tokens=10,
        estimated=estimated,
        day=day,
    )


async def test_a_connection_is_created_disabled_with_its_facts_at_revision_one(models) -> None:
    row = await _create(models)
    assert row["enabled"] is False
    assert (row["config_revision"], row["credential_revision"]) == (1, 1)
    assert row["model_checks"]["m1"]["revision"] == 1
    # Nothing is chosen or limited per connection any more.
    assert not {"default_model", "is_default", "user_daily_budget_microusd"} & set(row)
    assert await models.list_operator_connections() == [row]
    with pytest.raises(ModelConnectionConflict):
        await _create(models, connection_id="oconn_" + "b" * 32, name="PROVIDER")


async def test_prices_are_stored_for_listed_models_and_removed_when_the_listing_has_none(
    models,
) -> None:
    await _create(models)
    free = ModelPrices(input=0, output=0)
    await models.set_operator_prices(
        connection_id=_ID, prices={"m1": _PRICES, "m2": free, "m9": _PRICES}
    )
    # A model the connection does not list takes no prices.
    assert (await models.operator_prices(connection_ids=[_ID]))[_ID] == {"m1": _PRICES, "m2": free}
    # Read again: new prices replace the old ones, and a model listed without any loses its.
    cheaper = ModelPrices(input=1, output=2, cache_write=3)
    await models.set_operator_prices(connection_id=_ID, prices={"m1": cheaper, "m2": None})
    assert (await models.operator_prices(connection_ids=[_ID]))[_ID] == {"m1": cheaper}
    other = "oconn_" + "b" * 32
    assert await models.operator_prices(connection_ids=[_ID, other]) == {
        _ID: {"m1": cheaper},
        other: {},
    }


async def test_context_sizes_follow_the_listing_with_or_without_prices(
    models, credential_db
) -> None:
    await _create(models)
    # An existing row has none until the listing is read again.
    await models.set_operator_prices(connection_id=_ID, prices={"m1": _PRICES})
    assert await models.operator_context_lengths(connection_ids=[_ID]) == {_ID: {}}
    await models.set_operator_prices(
        connection_id=_ID,
        prices={"m1": _PRICES, "m2": None, "m9": None},
        context_lengths={"m1": 200_000, "m2": 131_072, "m9": 8_192},
    )
    other = "oconn_" + "b" * 32
    assert await models.operator_context_lengths(connection_ids=[_ID, other]) == {
        _ID: {"m1": 200_000, "m2": 131_072},
        other: {},
    }
    # A size alone is no price, so the model's use is still recorded by tokens.
    assert (await models.operator_prices(connection_ids=[_ID]))[_ID] == {"m1": _PRICES}
    await models.set_operator_prices(
        connection_id=_ID,
        prices={"m1": None, "m2": _PRICES},
        context_lengths={"m1": 400_000, "m2": None},
    )
    assert (await models.operator_context_lengths(connection_ids=[_ID]))[_ID] == {"m1": 400_000}
    of_one = PostgresModelConnectionRepository(credential_db).operator_context_length
    assert await of_one(connection_id=_ID, model="m1") == 400_000
    assert await of_one(connection_id=_ID, model="m2") is None
    assert await of_one(connection_id=other, model="m1") is None
    assert (await models.operator_prices(connection_ids=[_ID]))[_ID] == {"m2": _PRICES}
    # A model the connection stops listing takes its size along.
    row = await models.update_operator_connection(connection_id=_ID, changes={"models": ["m2"]})
    assert row is not None
    assert await models.operator_context_lengths(connection_ids=[_ID]) == {_ID: {}}
    assert await models.operator_context_lengths(connection_ids=[]) == {}


async def test_only_disabling_and_a_new_base_url_move_the_revision_processes_are_bound_to(
    models,
) -> None:
    row = await _enabled(models)
    renamed = await models.update_operator_connection(
        connection_id=_ID, changes={"name": "Renamed"}
    )
    assert renamed is not None and renamed["credential_revision"] == 1

    rotated = await models.commit_verified_operator_update(
        connection_id=_ID,
        expected=renamed,
        changes={"api_key_ciphertext": "new-ciphertext"},
        model_checks={"m1": _SUPPORTED, "m2": _SUPPORTED},
    )
    # A new key: every model's facts are replaced, and no process needs closing.
    assert rotated is not None
    assert (rotated["credential_revision"], rotated["config_revision"]) == (1, 2)
    assert rotated["model_checks"]["m1"]["revision"] == 2

    moved = await models.commit_verified_operator_update(
        connection_id=_ID,
        expected=rotated,
        changes={"base_url": "https://other.example/v1"},
        model_checks={"m1": _SUPPORTED, "m2": _SUPPORTED},
    )
    assert moved is not None
    assert (moved["credential_revision"], moved["config_revision"]) == (2, 3)

    # An edit verified against the row as it was before is not applied on top.
    assert (
        await models.commit_verified_operator_update(
            connection_id=_ID,
            expected=row,
            changes={"api_key_ciphertext": "late"},
            model_checks={"m1": _SUPPORTED, "m2": _SUPPORTED},
        )
        is None
    )
    disabled = await models.update_operator_connection(
        connection_id=_ID, changes={"enabled": False}
    )
    assert disabled is not None and disabled["credential_revision"] == 3


@pytest.mark.parametrize(
    ("before", "after", "base_url", "raised"),
    [(True, False, False, 1), (False, True, False, 0), (True, False, True, 1)],
)
async def test_a_verified_edit_turns_a_connection_on_or_off_in_the_same_write(
    models, before, after, base_url, raised
) -> None:
    row = await (_enabled(models) if before else _create(models))
    updated = await models.commit_verified_operator_update(
        connection_id=_ID,
        expected=row,
        changes={
            "enabled": after,
            "api_key_ciphertext": "new-ciphertext",
            **({"base_url": "https://other.example/v1"} if base_url else {}),
        },
        model_checks={"m1": _SUPPORTED, "m2": _SUPPORTED},
    )
    assert updated is not None and updated["enabled"] is after
    assert updated["credential_revision"] == row["credential_revision"] + raised


@pytest.mark.parametrize("second", ["create", "edit"])
async def test_saves_at_the_same_time_list_a_model_once(models, credential_db, second) -> None:
    def create(letter: str):
        return _create(
            models, connection_id="oconn_" + letter * 32, name=letter, listed=("shared",)
        )

    row = await _create(models)
    other = (
        create("c")
        if second == "create"
        else models.commit_verified_operator_update(
            connection_id=_ID,
            expected=row,
            changes={"models": ["m1", "m2", "shared"]},
            model_checks=dict.fromkeys(["m1", "m2", "shared"], _SUPPORTED),
        )
    )
    outcomes = await run_from_one_lock(
        credential_db, "agent-operator-model-connections", create("b"), other
    )

    [refused] = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
    assert isinstance(refused, ModelConnectionModelTaken) and refused.model == "shared"
    listed = [m for row in await models.list_operator_connections() for m in row["models"]]
    assert sorted(listed) == ["m1", "m2", "shared"]


async def test_a_removed_model_takes_its_facts_and_its_prices(models) -> None:
    await _enabled(models)
    row = await models.update_operator_connection(connection_id=_ID, changes={"models": ["m2"]})
    assert row is not None
    assert row["models"] == ["m2"] and list(row["model_checks"]) == ["m2"]
    assert list((await models.operator_prices(connection_ids=[_ID]))[_ID]) == ["m2"]
    # A list that adds a model needs a verification, so this path refuses it.
    assert (
        await models.update_operator_connection(connection_id=_ID, changes={"models": ["m2", "m3"]})
        is None
    )


async def test_a_verified_edit_that_lists_other_models_drops_the_removed_ones_prices(
    models,
) -> None:
    row = await _enabled(models)
    moved = await models.commit_verified_operator_update(
        connection_id=_ID,
        expected=row,
        changes={"api_key_ciphertext": "new-ciphertext", "models": ["m2", "m3"]},
        model_checks={"m2": _SUPPORTED, "m3": _SUPPORTED},
    )
    assert moved is not None and moved["models"] == ["m2", "m3"]
    assert list((await models.operator_prices(connection_ids=[_ID]))[_ID]) == ["m2"]


_FAST = {"description": "Fast", "recommended": False}
_BEST = {"description": "Strongest", "recommended": True}


async def test_notes_are_kept_for_listed_models_and_move_no_revision(models) -> None:
    row = await _enabled(models)
    assert row["model_notes"] == {}
    noted = await models.set_operator_model_notes(
        connection_id=_ID, notes={"m1": _FAST, "m2": _BEST, "m9": _FAST}
    )
    # A model the connection does not list keeps no note.
    assert noted is not None and noted["model_notes"] == {"m1": _FAST, "m2": _BEST}
    assert (noted["credential_revision"], noted["config_revision"]) == (1, 1)
    assert noted["model_checks"] == row["model_checks"]
    [listed] = await models.list_operator_connections()
    assert listed["model_notes"] == {"m1": _FAST, "m2": _BEST}
    # Every note at once: one left out is gone.
    replaced = await models.set_operator_model_notes(connection_id=_ID, notes={"m2": _BEST})
    assert replaced is not None and replaced["model_notes"] == {"m2": _BEST}
    assert (
        await models.set_operator_model_notes(connection_id="oconn_" + "b" * 32, notes={})
    ) is None


async def test_a_removed_model_takes_its_note_along(models) -> None:
    await _enabled(models)
    await models.set_operator_model_notes(connection_id=_ID, notes={"m1": _FAST, "m2": _BEST})
    shrunk = await models.update_operator_connection(connection_id=_ID, changes={"models": ["m2"]})
    assert shrunk is not None and shrunk["model_notes"] == {"m2": _BEST}
    # A rename keeps every note.
    renamed = await models.update_operator_connection(connection_id=_ID, changes={"name": "R"})
    assert renamed is not None and renamed["model_notes"] == {"m2": _BEST}
    moved = await models.commit_verified_operator_update(
        connection_id=_ID,
        expected=renamed,
        changes={"api_key_ciphertext": "new-ciphertext", "models": ["m3"]},
        model_checks={"m3": _SUPPORTED},
    )
    assert moved is not None and moved["model_notes"] == {}
    await models.set_operator_model_notes(connection_id=_ID, notes={"m3": _FAST})
    rotated = await models.commit_verified_operator_update(
        connection_id=_ID,
        expected=moved,
        changes={"api_key_ciphertext": "newer-ciphertext"},
        model_checks={"m3": _SUPPORTED},
    )
    # A verified edit that keeps a model keeps its note.
    assert rotated is not None and rotated["model_notes"] == {"m3": _FAST}
    deleted = await models.delete_operator_connection(connection_id=_ID)
    assert deleted is not None and deleted["model_notes"] == {}
    # A tombstone takes no note.
    assert await models.set_operator_model_notes(connection_id=_ID, notes={"m3": _FAST}) is None


async def test_deleting_erases_the_key_and_keeps_a_tombstone(models) -> None:
    await _enabled(models)
    deleted = await models.delete_operator_connection(connection_id=_ID)
    assert deleted is not None
    assert deleted["api_key_ciphertext"] is None and not deleted["enabled"]
    assert deleted["deleted_at"] is not None and deleted["credential_revision"] == 2
    assert await models.list_operator_connections() == []
    # A turn that names it still finds a row to be refused by.
    tombstone = await models.get_operator_connection(connection_id=_ID)
    assert tombstone is not None and tombstone["deleted_at"] is not None
    assert await models.delete_operator_connection(connection_id=_ID) is None
    # Its name is free again.
    await _create(models, connection_id="oconn_" + "b" * 32)


async def test_use_is_recorded_per_day_account_and_model(models) -> None:
    await _enabled(models)
    await _record(models, model="m1", cost=1_200)
    await _record(models, model="m2", cost=800, estimated=True)
    await _record(models, model="m2", cost=1_000)
    await _record(models, user="user-2", cost=2_999)
    # A model listed without prices is recorded by its tokens, at no cost.
    await _record(models, user="user-3", cost=0)

    today = datetime.now(UTC).date()
    rows = await models.operator_usage(connection_id=_ID, start=today, end=today, limit=10)
    # The dearest first within a day.
    assert [(row["user_id"], row["model"], row["cost_microusd"]) for row in rows] == [
        ("user-2", "m1", 2_999),
        ("user-1", "m2", 1_800),
        ("user-1", "m1", 1_200),
        ("user-3", "m1", 0),
    ]
    assert dict(rows[1]) == {
        "day": today,
        "user_id": "user-1",
        "model": "m2",
        "requests": 2,
        "cost_microusd": 1_800,
        "input_tokens": 200,
        "cache_read_tokens": 120,
        "cache_write_tokens": 0,
        "output_tokens": 20,
        "estimated_requests": 1,
    }


async def test_requests_that_end_together_are_all_recorded(models) -> None:
    await _enabled(models)
    await asyncio.gather(*(_record(models, cost=7) for _ in range(40)))
    today = datetime.now(UTC).date()
    [row] = await models.operator_usage(connection_id=_ID, start=today, end=today, limit=10)
    assert (row["requests"], row["cost_microusd"]) == (40, 280)


async def test_use_belongs_to_its_utc_day(models) -> None:
    await _enabled(models)
    today = datetime.now(UTC).date()
    yesterday = today - timedelta(days=1)
    # A record written later lands on the day its answer ended.
    await _record(models, cost=1_000, day=yesterday)
    await _record(models, cost=400)
    rows = await models.operator_usage(
        connection_id=_ID, start=today - timedelta(days=7), end=today, limit=10
    )
    assert [(row["day"], row["cost_microusd"]) for row in rows] == [
        (today, 400),
        (yesterday, 1_000),
    ]
    assert (
        await models.operator_usage(connection_id=_ID, start=today, end=today, limit=1) == rows[:1]
    )


async def test_owners_are_offered_every_enabled_connection_oldest_first(models) -> None:
    await _enabled(models)
    await _create(models, connection_id="oconn_" + "b" * 32, name="Disabled", listed=("m3",))
    [source] = await models.enabled_operator_connections()
    assert source["id"] == _ID and source["models"] == ["m1", "m2"]
    later = "oconn_" + "c" * 32
    await _create(models, connection_id=later, name="Later", listed=("m4",))
    # Enabled with no prices, and nothing else set.
    enabled = await models.update_operator_connection(
        connection_id=later, changes={"enabled": True}
    )
    assert enabled is not None and enabled["enabled"]
    assert (await models.operator_prices(connection_ids=[later]))[later] == {}
    assert [row["id"] for row in await models.enabled_operator_connections()] == [_ID, later]
    await models.delete_operator_connection(connection_id=_ID)
    assert await models.enabled_operator_connections() == [enabled]


async def _turn_on_provided(db, store, models) -> tuple[dict, dict, dict]:
    """A running shared-live turn whose job names the provided connection."""
    await _enabled(models)
    job, claim, sandbox = await _reserve_shared_chat(store)
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET model_connection_id = $2 WHERE id = $1", job["id"], _ID
        )
    return job, claim, sandbox


async def _bind(store, job, sandbox, *, revision: int = 1) -> bool:
    return await store.model_connections.bind_operator_residency(
        user_id=job["user_id"],
        connection_id=_ID,
        revision=revision,
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
    )


async def test_the_placeholder_resolves_only_for_the_residency_bound_to_the_connection(
    credential_db,
    credential_store: Storage,
    models,
) -> None:
    job, claim, sandbox = await _turn_on_provided(credential_db, credential_store, models)
    lookup = {
        "thread_id": job["thread_id"],
        "residency_generation": sandbox["residency_generation"],
    }

    unbound = await models.resolve_model_relay_caller(**lookup)
    assert unbound is not None and unbound["bound_revision"] is None

    assert await _bind(credential_store, job, sandbox)
    caller = await models.resolve_model_relay_caller(**lookup)
    assert caller is not None
    assert (caller["job_id"], caller["attempt_id"], caller["user_id"]) == (
        job["id"],
        claim["attempt_id"],
        job["user_id"],
    )
    assert caller["connection"]["id"] == _ID and caller["bound_revision"] == 1
    # Each model's verification, which decides the models the relay serves.
    assert model_paths(caller["connection"], "m1") and model_paths(caller["connection"], "m2")
    # Every model's prices: the relay asks before it reads which model a
    # request names.
    assert caller["prices"] == {"m1": _PRICES, "m2": _PRICES}
    assert "allowance" not in caller and "global_concurrency" not in caller
    # A model listed without prices has none to read.
    await models.set_operator_prices(connection_id=_ID, prices={"m2": None})
    unpriced = await models.resolve_model_relay_caller(**lookup)
    assert unpriced is not None and unpriced["prices"] == {"m1": _PRICES}

    # Another residency generation, and Stop, buy nothing.
    assert (
        await models.resolve_model_relay_caller(
            thread_id=job["thread_id"],
            residency_generation=sandbox["residency_generation"] + 1,
        )
        is None
    )
    async with credential_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", job["id"])
    assert await models.resolve_model_relay_caller(**lookup) is None


async def test_a_turn_on_an_owner_connection_resolves_to_no_provided_connection(
    credential_db,
    credential_store: Storage,
    models,
) -> None:
    await _enabled(models)
    job, _claim, sandbox = await _reserve_shared_chat(credential_store)
    caller = await models.resolve_model_relay_caller(
        thread_id=job["thread_id"],
        residency_generation=sandbox["residency_generation"],
    )
    # A live turn, so not a 401; but nothing of the deployment's to use.
    assert caller is not None and caller["connection"] is None
    assert caller["prices"] == {}


async def _owner_connection(store, *, owner: str) -> dict[str, Any]:
    await admit_owner(store, owner)
    return await store.model_connections.create_model_connection(
        user_id=owner,
        values={
            "id": "mconn_" + ("1" if owner == OWNER_ID else "2") * 32,
            "name": "Mine",
            "base_url": "https://provider.example/v1",
            "models": ["m1"],
            "api_key_ciphertext": f"ciphertext-of-{owner}",
            "model_checks": {"m1": _SUPPORTED},
        },
    )


async def test_the_placeholder_of_a_relayed_owner_turn_resolves_to_that_owners_connection(
    credential_db,
    credential_store: Storage,
    models,
) -> None:
    """While a secret keeps the key out of the sandbox, the relay serves the owner's own."""
    await _enabled(models)
    job, claim, sandbox = await _reserve_shared_chat(credential_store, user_id=OWNER_ID)
    mine = await _owner_connection(credential_store, owner=job["user_id"])
    async with credential_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET model_connection_id = $2 WHERE id = $1", job["id"], mine["id"]
        )
    lookup = {
        "thread_id": job["thread_id"],
        "residency_generation": sandbox["residency_generation"],
    }

    unbound = await models.resolve_model_relay_caller(**lookup)
    assert unbound is not None and unbound["owned"] and unbound["bound_revision"] is None

    assert await credential_store.model_connections.bind_residency(
        user_id=job["user_id"],
        connection_id=mine["id"],
        revision=1,
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
    )
    caller = await models.resolve_model_relay_caller(**lookup)
    assert caller is not None and caller["owned"]
    assert (caller["job_id"], caller["attempt_id"], caller["user_id"]) == (
        job["id"],
        claim["attempt_id"],
        job["user_id"],
    )
    connection = caller["connection"]
    assert (connection["id"], connection["user_id"]) == (mine["id"], job["user_id"])
    assert connection["api_key_ciphertext"] == f"ciphertext-of-{job['user_id']}"
    assert connection["models"] == ["m1"] and connection["enabled"]
    assert caller["bound_revision"] == connection["credential_revision"] == 1
    # Each model's verification at the revision it tested, decoded: the
    # relay serves only a model an agent can use on the connection.
    assert connection["model_checks"]["m1"]["revision"] == connection["config_revision"]
    assert set(model_paths(connection, "m1")) == {"claude-code", "codex", "kilo", "opencode", "pi"}
    assert model_paths(connection, "m2") == {}
    # The owner's provider bills the owner: no listed price is ever read.
    assert caller["prices"] == {}

    # A disabled connection is still read, so the relay can say why it refuses.
    await credential_store.model_connections.update_model_connection(
        user_id=job["user_id"], connection_id=mine["id"], changes={"enabled": False}
    )
    disabled = await models.resolve_model_relay_caller(**lookup)
    assert disabled is not None and not disabled["connection"]["enabled"]

    # Stop buys nothing, as on any connection.
    async with credential_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", job["id"])
    assert await models.resolve_model_relay_caller(**lookup) is None


async def test_a_turn_naming_somebody_elses_connection_resolves_to_none_of_it(
    credential_db,
    credential_store: Storage,
    models,
) -> None:
    """The relay reads an owner connection as the turn's owner, and as nobody else."""
    job, _claim, sandbox = await _reserve_shared_chat(credential_store)
    theirs = await _owner_connection(credential_store, owner=OTHER_OWNER_ID)
    async with credential_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET model_connection_id = $2 WHERE id = $1", job["id"], theirs["id"]
        )
    caller = await models.resolve_model_relay_caller(
        thread_id=job["thread_id"],
        residency_generation=sandbox["residency_generation"],
    )
    assert caller is not None and caller["owned"]
    assert caller["connection"] is None and caller["bound_revision"] is None


async def test_a_binding_and_a_change_cannot_both_win(
    credential_db,
    credential_store: Storage,
    models,
) -> None:
    job, _claim, sandbox = await _turn_on_provided(credential_db, credential_store, models)

    # The change first: a binding at the old revision is refused.
    await models.update_operator_connection(connection_id=_ID, changes={"enabled": False})
    assert not await _bind(credential_store, job, sandbox)
    await models.update_operator_connection(connection_id=_ID, changes={"enabled": True})
    assert not await _bind(credential_store, job, sandbox, revision=1)

    # The binding first: the change's release finds it.
    assert await _bind(credential_store, job, sandbox, revision=2)
    end = credential_store.residency.end_stale_residencies
    assert await end(connection_id=_ID) == EndedResidencies()
    await models.update_operator_connection(connection_id=_ID, changes={"enabled": False})
    [released] = (await end(connection_id=_ID)).released
    assert (released["thread_id"], released["generation"]) == (
        job["thread_id"],
        sandbox["residency_generation"],
    )
    # Released once.
    assert await end(connection_id=_ID) == EndedResidencies()


async def test_another_owners_residency_cannot_be_bound(
    credential_db,
    credential_store: Storage,
    models,
) -> None:
    job, _claim, sandbox = await _turn_on_provided(credential_db, credential_store, models)
    assert not await credential_store.model_connections.bind_operator_residency(
        user_id="somebody-else",
        connection_id=_ID,
        revision=1,
        thread_id=job["thread_id"],
        generation=sandbox["residency_generation"],
    )


async def test_the_key_health_mark_keeps_when_it_started(models) -> None:
    await _enabled(models)
    await models.mark_operator_key_refused(connection_id=_ID, config_revision=1, refused=True)
    first = (await models.get_operator_connection(connection_id=_ID))["key_refused_at"]
    assert first is not None
    await models.mark_operator_key_refused(connection_id=_ID, config_revision=1, refused=True)
    assert (await models.get_operator_connection(connection_id=_ID))["key_refused_at"] == first
    await models.mark_operator_key_refused(connection_id=_ID, config_revision=1, refused=False)
    assert (await models.get_operator_connection(connection_id=_ID))["key_refused_at"] is None


async def test_a_late_answer_about_a_replaced_key_does_not_mark_the_new_one(models) -> None:
    old = await _enabled(models)
    new = await models.commit_verified_operator_update(
        connection_id=_ID,
        expected=old,
        changes={"api_key_ciphertext": "another-ciphertext"},
        model_checks={},
    )
    assert new["config_revision"] == old["config_revision"] + 1

    async def mark(connection: dict[str, Any], refused: bool) -> Any:
        await models.mark_operator_key_refused(
            connection_id=_ID, config_revision=connection["config_revision"], refused=refused
        )
        return (await models.get_operator_connection(connection_id=_ID))["key_refused_at"]

    assert await mark(old, True) is None
    marked = await mark(new, True)
    assert marked is not None
    assert await mark(old, False) == marked


async def test_hosts_that_reach_the_relay_are_counted(credential_store: Storage, models) -> None:
    assert await models.model_relay_host_count() == 0
    await credential_store.host_pool.register_host(
        host="relay-host",
        credential_hash="hash",
        capabilities=["shared-sandbox-v1", "model-relay-v1"],
        slots_total=1,
    )
    await credential_store.host_pool.register_host(
        host="plain-host",
        credential_hash="hash-2",
        capabilities=["shared-sandbox-v1"],
        slots_total=1,
    )
    assert await models.model_relay_host_count() == 1
