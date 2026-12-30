"""What a save of a model connection checks and does, step by step, on both sides.

An owner's connections and the ones the deployment provides are saved by different routes. Each
test holds the whole answer of a refusal, the order in which refusals come, or the order of what a
save does: what it asks the provider, writes, closes and records. The provider stands below the
code that asks it (``RecordedProvider``), so none of this depends on which module does what.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_admin_operator_models_api import ADMIN, PATH as PROVIDED, _Repository
from tests.servers.test_model_connections_api import PATH as OWNED, FakeModelConnections, _HostPool
from tests.support.recorded_provider import RecordedProvider, found
from tests.support.services import use_services

from cloud_agent.api import admin_operator_models, model_connections as api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.api.model_connections import ModelStatusView
from cloud_agent.application.models.model_connection_check import CHECK_MESSAGES, CHECKS_PER_HOUR
from cloud_agent.domain.model_connections import FAILED, ModelConnectionConflict
from cloud_agent.domain.residency import EndedResidencies
from cloud_agent_shared.model_connections import MAX_MODELS, PROTOCOLS

if TYPE_CHECKING:
    from collections.abc import Callable

    from httpx import Response

    Journal = list[tuple[str, ...]]

OWNER = "owner-1"
KEY, NEW_KEY = "sk-first-key-0123456789", "sk-second-key-0123456789"
URL, NEW_URL = "https://models.example/v1", "https://moved.example/v1"
_SWITCH = "AGENT_MODEL_CONNECTIONS_ENABLED"
_CIPHERS = {
    OWNED: "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY",
    PROVIDED: "AGENT_SETTINGS_ENCRYPTION_KEY",
}


class _Noted:
    """A fake store's part, whose writes are noted when they are made."""

    def __init__(self, fake: Any, journal: Journal, notes: dict[str, str]) -> None:
        self._fake, self._journal, self._notes = fake, journal, notes

    def __getattr__(self, name: str) -> Any:
        method = getattr(self._fake, name)
        if name not in self._notes:
            return method

        async def noted(**arguments: Any) -> Any:
            changes = arguments.get("changes")
            columns = () if changes is None else (",".join(sorted(changes)),)
            self._journal.append((self._notes[name], *columns))
            return await method(**arguments)

        return noted


def _one_name(rows: dict[str, Any], connection_id: str, changes: dict[str, Any]) -> None:
    """Both tables' rule: a name is used once among the live connections of one side."""
    for row in rows.values():
        same = row["name"].lower() == changes.get("name", "").lower()
        if same and row["id"] != connection_id and row["deleted_at"] is None:
            raise ModelConnectionConflict(changes["name"])


class _OwnedConnections(FakeModelConnections):
    """The owner suite's fake, whose writes also keep the names apart."""

    async def update_model_connection(self, *, user_id, connection_id, changes):
        _one_name(self.rows, connection_id, changes)
        return await super().update_model_connection(
            user_id=user_id, connection_id=connection_id, changes=changes
        )


class _ProvidedConnections(_Repository):
    """The admin suite's fake, whose writes also keep the names apart."""

    async def update_operator_connection(self, *, connection_id, changes):
        _one_name(self.rows, connection_id, changes)
        return await super().update_operator_connection(
            connection_id=connection_id, changes=changes
        )

    async def commit_verified_operator_update(
        self, *, connection_id, expected, changes, model_checks
    ):
        _one_name(self.rows, connection_id, changes)
        return await super().commit_verified_operator_update(
            connection_id=connection_id,
            expected=expected,
            changes=changes,
            model_checks=model_checks,
        )


class _World:
    """Both routes, over fakes of the two tables, with one journal of what happens."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.journal: Journal = []
        self.provider = RecordedProvider(self.journal).install(monkeypatch)
        self.owned = _OwnedConnections()
        self.provided = _ProvidedConnections()
        self.monkeypatch = monkeypatch
        self.audit: list[dict[str, Any]] = []
        self.ended = EndedResidencies()

        async def record_admin_action(**row: Any) -> None:
            self.audit.append(row)
            self.journal.append(("audit", row["action"].rpartition(".")[2]))

        async def end_stale_residencies(*, connection_id: str) -> EndedResidencies:
            self.journal.append(("close users",))
            return self.ended

        self.store = SimpleNamespace(
            model_connections=_Noted(
                self.owned,
                self.journal,
                {
                    "reserve_model_connection_checks": "reserve",
                    "create_model_connection": "create",
                    "update_model_connection": "write",
                    "commit_verified_update": "write if unchanged",
                    "delete_model_connection": "delete",
                },
            ),
            operator_models=_Noted(
                self.provided,
                self.journal,
                {
                    "create_operator_connection": "create",
                    "update_operator_connection": "write",
                    "commit_verified_operator_update": "write if unchanged",
                    "delete_operator_connection": "delete",
                    "set_operator_prices": "write prices",
                    "set_operator_model_notes": "write notes",
                },
            ),
            residency=SimpleNamespace(end_stale_residencies=end_stale_residencies),
            host_pool=_HostPool(),
            audit=SimpleNamespace(record_admin_action=record_admin_action),
            local_accounts=SimpleNamespace(),
        )
        self.app = FastAPI()
        use_services(self.app)
        self.app.include_router(api.router)
        self.app.include_router(admin_operator_models.router)
        self.app.dependency_overrides[get_storage] = lambda: self.store
        self.app.dependency_overrides[require_agent_owner] = lambda: {"user_id": OWNER}

    async def call(self, method: str, path: str, body: Any = None) -> Response:
        async with AsyncClient(
            transport=ASGITransport(app=self.app), base_url="http://test", headers=ADMIN
        ) as client:
            return await client.request(method, path, json=body)

    async def add(self, side: str, name: str = "Mine", *models: str) -> str:
        """A saved connection of one side, whose steps are not in the journal."""
        listing, self.provider.listing = self.provider.listing, list(models or ("model-1",))
        response = await self.call("POST", side, _new(side, name, *models))
        assert response.status_code == 201, response.text
        self.provider.listing = listing
        self.owned.checks.clear()
        self.audit.clear()
        self.journal.clear()
        return response.json()["id"]

    def rows(self, side: str) -> dict[str, dict[str, Any]]:
        return self.owned.rows if side == OWNED else self.provided.rows

    def without_cipher(self, side: str) -> Callable[[], None]:
        """Take the side's encryption key away; answers what gives it back."""
        self.monkeypatch.delenv(_CIPHERS[side])
        return lambda: self.monkeypatch.setenv(_CIPHERS[side], _SECRET)

    def switched_off(self) -> Callable[[], None]:
        self.monkeypatch.setenv(_SWITCH, "false")
        return lambda: self.monkeypatch.setenv(_SWITCH, "true")

    def another_took(self, side: str, *models: str) -> Callable[[], None]:
        """Another connection of the side that lists ``models``; answers what removes it."""
        row = next(iter(self.rows(side).values()))
        other = {"id": "other", "name": "Other", "models": list(models), "deleted_at": None}
        self.rows(side)["other"] = {**row, **other}
        return lambda: self.rows(side).pop("other") and None


_SECRET = "connection-saves-encryption-key-0123456789"


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    for name in _CIPHERS.values():
        monkeypatch.setenv(name, _SECRET)
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN["Authorization"].split()[1])
    monkeypatch.setenv(_SWITCH, "true")
    return _World(monkeypatch)


def _new(side: str, name: str = "Mine", *models: str, key: str = KEY) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "base_url": URL, "api_key": key}
    return {**body, "models": list(models or ("model-1",))} if side == OWNED else body


def _error(kind: str, message: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, **fields, "message": message}


def _unverified(message: str, **found: str) -> dict[str, Any]:
    """The refusal of a verification, which lists what was found of each model (``_answered``)."""
    models = [(name.replace("_", "-"), status) for name, status in found.items()]
    return _error("model_connection_verification_failed", message, models=models)


def _answered(response: Response) -> Any:
    """A refusal's body, with each model it lists cut down to its id and status.

    A model is listed as the connection's own page would show it, every field in its place.
    """
    body = response.json()
    error = body["detail"]["error"]
    if "models" in error:
        for model in error["models"]:
            assert json.dumps(ModelStatusView(**model).model_dump()) == json.dumps(model)
        error["models"] = [(model["model"], model["status"]) for model in error["models"]]
    return body


async def _refused_in_order(
    world: _World,
    ask: Callable[[], Any],
    *steps: tuple[int, dict[str, Any], Callable[[], Any]],
) -> Response:
    """Every reason to refuse is there at once; each is the answer until it is taken away.

    Nothing is written meanwhile, and the answer once none is left is returned.
    """
    for status, error, take_away in steps:
        response = await ask()
        answer = _answered(response)
        assert (response.status_code, answer) == (status, {"detail": {"error": error}})
        assert list(answer["detail"]["error"]) == list(error)
        assert response.headers["cache-control"] == "no-store"
        assert "retry-after" not in response.headers
        take_away()
    writes = [
        entry for entry in world.journal if entry[0].startswith(("write", "create", "delete"))
    ]
    assert {entry[0] for entry in writes} <= {"write if unchanged"}
    assert ("close users",) not in world.journal and world.audit == []
    world.journal.clear()
    return await ask()


OWNER_OFF = _error(
    "model_connections_disabled", "This deployment has not turned on model connections."
)
PROVIDED_OFF = _error(
    "model_connections_disabled", "This deployment has model connections switched off."
)
OWNER_CIPHER = _error(
    "model_connections_unconfigured",
    "Model connections need the deployment's credential encryption key.",
)
PROVIDED_CIPHER = _error(
    "operator_model_connections_unconfigured",
    "Provided models need the deployment's settings encryption key.",
)
OWNER_MISSING = _error("model_connection_not_found", "Model connection not found.")
PROVIDED_MISSING = _error(
    "operator_model_connection_not_found", "Provided model connection not found."
)
_CHANGED = "The connection changed while this was being saved. Nothing was saved; try again."
OWNER_CHANGED = _error("model_connection_changed", _CHANGED)
PROVIDED_CHANGED = _error("operator_model_connection_changed", _CHANGED)
TOO_SLOW = _error(
    "model_connection_verification_timeout",
    "Verification took too long. Nothing was saved; check the Base URL and try again.",
)
SAVE_LIMIT = _error(
    "model_connection_check_limit",
    "Too many verifications in the last hour. Nothing was saved; try again later.",
)
CHECK_LIMIT = _error(
    "model_connection_check_limit", "Too many checks in the last hour. Try again later."
)


def _owner_took(model: str, name: str = "Other") -> dict[str, Any]:
    return _error(
        "model_connection_model_taken",
        f"{model} is already on your connection {name}.",
        taken={"model": model, "connection": name},
    )


def _provided_took(model: str, name: str = "Other") -> dict[str, Any]:
    return _error(
        "operator_model_model_taken",
        f"{model} is already provided by {name}.",
        taken={"model": model, "connection": name},
    )


#: What a listing declares of a model's reasoning levels.
_DECLARED = {
    protocol: {"status": "supported", "levels": ["high"], "source": "x", "reason": ""}
    for protocol in PROTOCOLS
}


def _over_the_limit(world: _World) -> Callable[[], None]:
    world.owned.checks = [OWNER] * CHECKS_PER_HOUR
    return world.owned.checks.clear


def _slow(world: _World) -> Callable[[], None]:
    """No check of a model ends in the time a save has."""
    from cloud_agent.application.models import model_connection_save as save

    limit = save.SAVE_TIMEOUT_S
    world.monkeypatch.setattr(save, "SAVE_TIMEOUT_S", 0.01)
    world.provider.hangs = "check model"

    def quick() -> None:
        world.monkeypatch.setattr(save, "SAVE_TIMEOUT_S", limit)
        world.provider.hangs = ""

    return quick


# -- the order of the refusals, and the whole of each ---------------------------------------


async def test_a_new_connection_of_an_owner_is_refused_in_this_order(world: _World) -> None:
    await world.add(OWNED, "Taken", "model-9")
    row = next(iter(world.rows(OWNED).values()))
    taken = world.another_took(OWNED, "model-2")
    world.provider.facts["model-2"] = found(FAILED, FAILED)
    switch, cipher = world.switched_off(), world.without_cipher(OWNED)
    limit, quick = _over_the_limit(world), _slow(world)
    response = await _refused_in_order(
        world,
        lambda: world.call("POST", OWNED, _new(OWNED, "taken", "model-1", "model-2")),
        (403, OWNER_OFF, switch),
        (503, OWNER_CIPHER, cipher),
        (
            409,
            _error("model_connection_name_taken", "You already have a connection named taken."),
            lambda: row.update(name="Renamed"),
        ),
        (409, _owner_took("model-2"), taken),
        (429, SAVE_LIMIT, limit),
        (504, TOO_SLOW, quick),
        (
            422,
            _unverified(
                "A model could not be verified for any agent. Nothing was saved.",
                model_1="ready",
                model_2="failed",
            ),
            world.provider.facts.clear,
        ),
    )
    assert response.status_code == 201


async def test_a_new_provided_connection_is_refused_in_this_order(world: _World) -> None:
    await world.add(PROVIDED, "Taken", "model-9")
    row = next(iter(world.rows(PROVIDED).values()))
    taken = world.another_took(PROVIDED, "model-2")
    world.provider.facts = {name: found(FAILED, FAILED) for name in ("model-1", "model-2")}
    switch, cipher = world.switched_off(), world.without_cipher(PROVIDED)
    quick = _slow(world)
    refused = "The provider's model list could not be read with this key: "

    def lists(answer: list[str] | int) -> Callable[[], None]:
        return lambda: setattr(world.provider, "listing", answer)

    world.provider.listing = 401
    response = await _refused_in_order(
        world,
        lambda: world.call("POST", PROVIDED, _new(PROVIDED, "taken")),
        (403, PROVIDED_OFF, switch),
        (503, PROVIDED_CIPHER, cipher),
        (
            409,
            _error(
                "operator_model_connection_name_taken",
                "A provided connection is already named taken.",
            ),
            lambda: row.update(name="Renamed"),
        ),
        (
            422,
            _error("operator_model_listing_failed", refused + CHECK_MESSAGES["auth"]),
            lists([]),
        ),
        (
            422,
            _error("operator_model_listing_empty", "The provider lists no model for this key."),
            lists([f"model-{number}" for number in range(MAX_MODELS + 1)]),
        ),
        (
            422,
            _error(
                "operator_model_listing_too_long",
                "The provider lists 17 models for this key, and a provided connection offers at "
                "most 16. Limit the key at the provider to the models this deployment should "
                "provide.",
            ),
            lists(["model-1", "model-2"]),
        ),
        (
            409,
            _provided_took("model-2"),
            taken,
        ),
        (504, TOO_SLOW, quick),
        (
            422,
            _unverified(
                "No model this key lists could be verified for any agent. Nothing was saved.",
                model_1="failed",
                model_2="failed",
            ),
            lambda: world.provider.facts.pop("model-1") and None,
        ),
    )
    # One model that works is enough here, where an owner's save needs every one.
    assert response.status_code == 201


async def test_an_owners_edit_is_refused_in_this_order(world: _World) -> None:
    connection = await world.add(OWNED, "Mine", "model-1")
    row = world.rows(OWNED)[connection]
    row["deleted_at"] = "gone"
    taken = world.another_took(OWNED, "model-2")
    switch, cipher = world.switched_off(), world.without_cipher(OWNED)
    limit, quick = _over_the_limit(world), _slow(world)
    world.provider.facts["model-2"] = found(FAILED, FAILED)
    body = {"name": "other", "base_url": NEW_URL, "models": ["model-1", "model-2"]}

    async def moved_on() -> None:
        row["credential_revision"] += 1

    def then_changes() -> None:
        world.provider.facts.clear()
        world.provider.meanwhile = moved_on

    response = await _refused_in_order(
        world,
        lambda: world.call("PATCH", f"{OWNED}/{connection}", body),
        (404, OWNER_MISSING, lambda: row.update(deleted_at=None)),
        (
            422,
            _error(
                "model_connection_key_required",
                "Enter the API key to save a changed Base URL. Nothing was saved.",
            ),
            lambda: body.update(api_key=NEW_KEY),
        ),
        (409, _owner_took("model-2"), lambda: world.rows(OWNED)["other"].update(models=[])),
        (403, OWNER_OFF, switch),
        (
            409,
            _error("model_connection_name_taken", "You already have a connection named other."),
            taken,
        ),
        (429, SAVE_LIMIT, limit),
        (504, TOO_SLOW, quick),
        (
            422,
            _unverified(
                "A model could not be verified for any agent. Nothing was saved.",
                model_1="ready",
                model_2="failed",
            ),
            then_changes,
        ),
        # Only now, with the provider asked, is it noticed that the key cannot be sealed.
        (503, OWNER_CIPHER, cipher),
        (409, OWNER_CHANGED, lambda: setattr(world.provider, "meanwhile", None)),
    )
    assert response.status_code == 200


async def test_an_edit_of_a_provided_connection_is_refused_in_this_order(world: _World) -> None:
    connection = await world.add(PROVIDED, "Mine", "model-1")
    row = world.rows(PROVIDED)[connection]
    row["deleted_at"] = "gone"
    taken = world.another_took(PROVIDED, "model-2")
    switch, cipher = world.switched_off(), world.without_cipher(PROVIDED)
    quick = _slow(world)
    world.provider.listing = 403
    world.provider.facts = {name: found(FAILED, FAILED) for name in ("model-1", "model-2")}
    body = {"name": "other", "base_url": NEW_URL}
    refused = "The provider's model list could not be read with this key: "

    def then_changes() -> None:
        world.provider.facts.clear()
        world.provided.moved_during_verification = True

    def still() -> None:
        world.provided.moved_during_verification = False

    response = await _refused_in_order(
        world,
        lambda: world.call("PATCH", f"{PROVIDED}/{connection}", body),
        (404, PROVIDED_MISSING, lambda: row.update(deleted_at=None)),
        (
            422,
            _error(
                "operator_model_connection_key_required",
                "Enter the API key to save a changed Base URL.",
            ),
            lambda: body.update(api_key=NEW_KEY),
        ),
        # The switch comes before the models here, and after them for an owner.
        (403, PROVIDED_OFF, switch),
        (
            422,
            _error("operator_model_listing_failed", refused + CHECK_MESSAGES["auth"]),
            lambda: setattr(world.provider, "listing", ["model-1", "model-2"]),
        ),
        (
            409,
            _provided_took("model-2"),
            lambda: world.rows(PROVIDED)["other"].update(models=[]),
        ),
        (
            409,
            _error(
                "operator_model_connection_name_taken",
                "A provided connection is already named other.",
            ),
            taken,
        ),
        (504, TOO_SLOW, quick),
        (
            422,
            _unverified(
                "No model this key lists could be verified for any agent. Nothing was saved.",
                model_1="failed",
                model_2="failed",
            ),
            then_changes,
        ),
        (503, PROVIDED_CIPHER, cipher),
        (409, PROVIDED_CHANGED, still),
    )
    assert response.status_code == 200


@pytest.mark.parametrize("side", [OWNED, PROVIDED])
async def test_an_edit_that_asks_no_provider_is_refused_in_this_order(
    world: _World, side: str
) -> None:
    connection = await world.add(side)
    row = world.rows(side)[connection]
    row["enabled"] = False
    taken = world.another_took(side)
    switch = world.switched_off()
    name_taken = (
        _error("model_connection_name_taken", "You already have a connection named other.")
        if side == OWNED
        else _error(
            "operator_model_connection_name_taken", "A provided connection is already named other."
        )
    )

    async def ask() -> Response:
        response = await world.call(
            "PATCH", f"{side}/{connection}", {"name": "other", "enabled": True}
        )
        # An owner's name is looked at by the write itself; nothing of a refused one is kept.
        world.journal[:] = [entry for entry in world.journal if entry[0] != "write"]
        assert response.status_code == 200 or row["enabled"] is False
        return response

    response = await _refused_in_order(
        world,
        ask,
        (403, OWNER_OFF if side == OWNED else PROVIDED_OFF, switch),
        (409, name_taken, taken),
    )
    assert response.status_code == 200
    assert (row["name"], row["enabled"]) == ("other", True)


async def test_reading_the_models_again_is_refused_in_this_order(world: _World) -> None:
    connection = await world.add(PROVIDED, "Mine", "model-1")
    row = world.rows(PROVIDED)[connection]
    row["deleted_at"] = "gone"
    sealed = row["api_key_ciphertext"]
    row["api_key_ciphertext"] = "nonsense"
    taken = world.another_took(PROVIDED, "model-2")
    switch, cipher = world.switched_off(), world.without_cipher(PROVIDED)
    quick = _slow(world)
    world.provider.listing = 500
    world.provider.facts["model-2"] = found(FAILED, FAILED)
    refused = "The provider's model list could not be read with this key: "

    def then_changes() -> None:
        world.provider.facts.clear()
        world.provided.moved_during_verification = True

    def still() -> None:
        world.provided.moved_during_verification = False

    response = await _refused_in_order(
        world,
        lambda: world.call("POST", f"{PROVIDED}/{connection}/refresh-models"),
        (403, PROVIDED_OFF, switch),
        (404, PROVIDED_MISSING, lambda: row.update(deleted_at=None)),
        (503, PROVIDED_CIPHER, cipher),
        (
            503,
            _error("operator_model_connections_unconfigured", "The stored key cannot be read."),
            lambda: row.update(api_key_ciphertext=sealed),
        ),
        (
            422,
            _error("operator_model_listing_failed", refused + CHECK_MESSAGES["upstream_error"]),
            lambda: setattr(world.provider, "listing", ["model-1", "model-2"]),
        ),
        (
            409,
            _provided_took("model-2"),
            taken,
        ),
        (504, TOO_SLOW, quick),
        (
            422,
            _unverified(
                "No model this key lists could be verified for any agent. Nothing was saved.",
                model_2="failed",
            ),
            then_changes,
        ),
        (409, PROVIDED_CHANGED, still),
    )
    assert response.status_code == 200


async def test_models_checked_again_change_the_sentence_of_a_refused_listing(
    world: _World,
) -> None:
    world.provider.facts["model-1"] = {
        "protocols": {"chat_completions": {"status": FAILED, "category": "too_slow"}}
    }
    created = await world.call("POST", PROVIDED, _new(PROVIDED))
    world.provider.listing = ["model-1", "model-2", "model-3"]
    world.provider.facts = {"model-3": found(FAILED, FAILED)}
    response = await world.call("POST", f"{PROVIDED}/{created.json()['id']}/refresh-models")
    assert response.status_code == 422
    assert _answered(response)["detail"]["error"] == _unverified(
        "No model this key lists anew could be verified for any agent. Nothing was saved.",
        model_3="failed",
    )


async def test_adding_a_model_is_refused_in_this_order(world: _World) -> None:
    connection = await world.add(OWNED, "Mine", "model-1")
    row = world.rows(OWNED)[connection]
    listed = [f"listed-{number}" for number in range(MAX_MODELS)]
    row.update(deleted_at="gone", models=listed)
    taken = world.another_took(OWNED, "model-2")
    switch, limit = world.switched_off(), _over_the_limit(world)
    world.provider.facts["model-2"] = found(FAILED, FAILED)

    def ask() -> Any:
        return world.call("POST", f"{OWNED}/{connection}/models", {"model": "model-2"})

    def add_again() -> None:
        row.update(models=["model-1"])

    response = await _refused_in_order(
        world,
        ask,
        (404, OWNER_MISSING, lambda: row.update(deleted_at=None)),
        (403, OWNER_OFF, switch),
        (
            422,
            _error(
                "model_connection_full",
                "This connection already lists 16 models. Remove one to add another.",
            ),
            add_again,
        ),
        (409, _owner_took("model-2"), taken),
        (429, SAVE_LIMIT, limit),
        (
            422,
            _unverified(
                "A model could not be verified for any agent. Nothing was saved.",
                model_2="failed",
            ),
            world.provider.facts.clear,
        ),
    )
    assert response.json()["models"] == ["model-1", "model-2"]
    # A model that is there is answered without the switch, a check or a write.
    world.switched_off()
    world.journal.clear()
    assert (await ask()).json() == response.json()
    assert world.journal == []


async def test_checking_a_model_again_is_refused_in_this_order(world: _World) -> None:
    connection = await world.add(OWNED, "Mine", "model-1", "model-2")
    row = world.rows(OWNED)[connection]
    row.update(deleted_at="gone", models=["model-2"])
    sealed = row["api_key_ciphertext"]
    row["api_key_ciphertext"] = "nonsense"
    switch, cipher = world.switched_off(), world.without_cipher(OWNED)
    limit, quick = _over_the_limit(world), _slow(world)
    world.provider.facts["model-1"] = found(FAILED, FAILED)

    async def moved_on() -> None:
        row["credential_revision"] += 1

    def then_changes() -> None:
        world.provider.meanwhile = moved_on

    def unusable_still() -> None:
        world.provider.meanwhile = None

    response = await _refused_in_order(
        world,
        lambda: world.call("POST", f"{OWNED}/{connection}/recheck", {"model": "model-1"}),
        (403, OWNER_OFF, switch),
        (404, OWNER_MISSING, lambda: row.update(deleted_at=None)),
        (
            404,
            _error("model_connection_model_not_listed", "That model is not on this connection."),
            lambda: row.update(models=["model-1", "model-2"]),
        ),
        (503, OWNER_CIPHER, cipher),
        (
            503,
            _error("model_connections_unconfigured", "The key cannot be read."),
            lambda: row.update(api_key_ciphertext=sealed),
        ),
        (
            429,
            _error(
                "model_connection_check_limit",
                "Too many checks in the last hour. Nothing was changed; try again later.",
            ),
            limit,
        ),
        (
            504,
            _error(
                "model_connection_verification_timeout",
                "Verification took too long. Nothing was changed; try again later.",
            ),
            lambda: (quick(), then_changes()),
        ),
        # A connection that moved on is said before what was found of its model.
        (409, OWNER_CHANGED, unusable_still),
        (
            422,
            _unverified(
                "The model could not be verified for any agent. Nothing was changed.",
                model_1="failed",
            ),
            lambda: (world.provider.facts.clear(), then_changes()),
        ),
        (409, OWNER_CHANGED, unusable_still),
    )
    assert response.status_code == 200


async def test_reading_the_reasoning_levels_is_refused_in_this_order(
    world: _World, listings: Any
) -> None:
    connection = await world.add(OWNED, "Mine", "model-1")
    row = world.rows(OWNED)[connection]
    row.update(deleted_at="gone", config_revision=2)
    sealed = row["api_key_ciphertext"]
    row["api_key_ciphertext"] = "nonsense"
    switch, cipher = world.switched_off(), world.without_cipher(OWNED)
    limit = _over_the_limit(world)
    listings.failures = (401, 401)

    def fails(*failures: Any) -> Callable[[], None]:
        return lambda: setattr(listings, "failures", failures)

    def then_changes() -> None:
        async def moved_on(_: Any) -> None:
            row["credential_revision"] += 1

        listings.during = moved_on

    def readable() -> None:
        listings.failures = ("", "")
        listings.answers["model-1"] = _DECLARED

    response = await _refused_in_order(
        world,
        lambda: world.call("POST", f"{OWNED}/{connection}/refresh-efforts"),
        (403, OWNER_OFF, switch),
        (404, OWNER_MISSING, lambda: row.update(deleted_at=None)),
        (
            409,
            _error(
                "model_connection_unverified",
                "No model on this connection is verified; save it again to verify it.",
            ),
            lambda: row.update(config_revision=1),
        ),
        # The hourly check is spent before the key is read; checking a model again does not.
        (429, CHECK_LIMIT, limit),
        (503, OWNER_CIPHER, cipher),
        (
            503,
            _error("model_connections_unconfigured", "The key cannot be read."),
            lambda: row.update(api_key_ciphertext=sealed),
        ),
        (
            422,
            _error(
                "model_connection_key_refused",
                "The provider refused this connection's key. Nothing was changed; update the key "
                "to read the reasoning levels again.",
            ),
            fails(404, 404),
        ),
        (
            422,
            _error(
                "model_connection_listing_unusable",
                "The provider's model list cannot be read at this Base URL. Nothing was changed; "
                "trying again will not help.",
            ),
            fails(503, 503),
        ),
        (
            422,
            _error(
                "model_connection_listing_unavailable",
                "Could not read the provider's model list. Nothing was changed; try again later.",
            ),
            then_changes,
        ),
        (409, OWNER_CHANGED, readable),
        (409, OWNER_CHANGED, lambda: setattr(listings, "during", None)),
    )
    assert response.status_code == 200


async def test_listing_the_models_for_the_form_is_refused_in_this_order(world: _World) -> None:
    connection = await world.add(OWNED, "Mine", "model-1")
    row = world.rows(OWNED)[connection]
    row["deleted_at"] = "gone"
    sealed = row["api_key_ciphertext"]
    row["api_key_ciphertext"] = "nonsense"
    switch, cipher = world.switched_off(), world.without_cipher(OWNED)
    limit = _over_the_limit(world)
    world.provider.listing = 429
    body = {"base_url": NEW_URL, "connection_id": connection}

    response = await _refused_in_order(
        world,
        lambda: world.call("POST", f"{OWNED}/discover-models", body),
        (403, OWNER_OFF, switch),
        (404, OWNER_MISSING, lambda: row.update(deleted_at=None)),
        (
            422,
            _error(
                "model_connection_key_required",
                "Enter the API key to list models at a changed Base URL.",
            ),
            lambda: body.update(base_url=URL),
        ),
        (503, OWNER_CIPHER, cipher),
        (
            503,
            _error("model_connections_unconfigured", "The key cannot be read."),
            lambda: row.update(api_key_ciphertext=sealed),
        ),
        (429, CHECK_LIMIT, limit),
        (
            422,
            _error("model_connection_rate_limited", CHECK_MESSAGES["rate_limited"]),
            lambda: setattr(world.provider, "listing", ["model-7"]),
        ),
    )
    assert (response.status_code, response.json()) == (200, {"models": ["model-7"]})


@pytest.mark.parametrize("side", [OWNED, PROVIDED])
async def test_how_long_a_provider_may_take_to_list_its_models(world: _World, side: str) -> None:
    waits: list[float] = []
    real = asyncio.timeout

    def noted(delay: float | None) -> asyncio.Timeout:
        waits.append(delay or 0.0)
        return real(0.01)

    world.provider.hangs = "list models"
    world.monkeypatch.setattr(asyncio, "timeout", noted)
    if side == OWNED:
        body = {"base_url": URL, "api_key": KEY}
        response = await world.call("POST", f"{OWNED}/discover-models", body)
        error = _error("model_connection_unreachable", CHECK_MESSAGES["unreachable"])
        limits = [70.0]
    else:
        response = await world.call("POST", PROVIDED, _new(PROVIDED))
        error = _error(
            "operator_model_listing_failed",
            "The provider's model list could not be read with this key: "
            + CHECK_MESSAGES["unreachable"],
        )
        limits = [15.0, 70.0]
    assert (response.status_code, response.json()["detail"]["error"]) == (422, error)
    assert waits == limits


@pytest.mark.parametrize("side", [OWNED, PROVIDED])
async def test_a_connection_that_is_not_there_is_the_same_whatever_is_asked(
    world: _World, side: str
) -> None:
    missing = OWNER_MISSING if side == OWNED else PROVIDED_MISSING
    # One id is the other side's kind, one no id at all.
    for connection in ("mconn_" + "0" * 32, "oconn_" + "0" * 32, "nothing"):
        for method, body in (("PATCH", {"name": "New"}), ("DELETE", None)):
            response = await world.call(method, f"{side}/{connection}", body)
            assert (response.status_code, response.json()) == (
                404,
                {"detail": {"error": missing}},
            )
    assert world.journal == []


@pytest.mark.parametrize("side", [OWNED, PROVIDED])
async def test_a_model_another_save_took_meanwhile_is_named_at_the_write(
    world: _World, side: str
) -> None:
    connection = await world.add(side, "Mine", "model-1")
    before = json.dumps(world.rows(side)[connection], default=str)

    async def take() -> None:
        if world.journal[-1][0] == "check model" and "other" not in world.rows(side):
            world.another_took(side, "model-2")

    world.provider.meanwhile = take
    body = {"models": ["model-1", "model-2"]} if side == OWNED else {"api_key": NEW_KEY}
    response = await world.call("PATCH", f"{side}/{connection}", body)
    assert (response.status_code, response.json()["detail"]["error"]) == (
        409,
        _owner_took("model-2") if side == OWNED else _provided_took("model-2"),
    )
    assert json.dumps(world.rows(side)[connection], default=str) == before
    assert ("close users",) not in world.journal and world.audit == []


# -- what a save does, in order --------------------------------------------------------------


def _checks(url: str, key: str, *models: str) -> Journal:
    return [("check model", url, key, model) for model in models]


async def test_what_an_owners_saves_do_and_in_which_order(world: _World, listings: Any) -> None:
    async def does(method: str, path: str, body: Any = None) -> Journal:
        world.journal.clear()
        response = await world.call(method, path, body)
        assert response.status_code < 300, response.text
        return list(world.journal)

    assert await does("POST", OWNED, _new(OWNED, "Mine", "model-1", "model-2")) == [
        ("reserve",),
        *_checks(URL, KEY, "model-1", "model-2"),
        ("create",),
    ]
    [connection] = world.owned.rows
    path = f"{OWNED}/{connection}"
    # Every edit has the processes on an older state closed, although a rename leaves none.
    assert await does("PATCH", path, {}) == [("write", ""), ("close users",)]
    assert await does("PATCH", path, {"name": "New", "enabled": True}) == [
        ("write", "name"),
        ("close users",),
    ]
    assert await does("PATCH", path, {"api_key": KEY}) == [("write", ""), ("close users",)]
    assert await does("PATCH", path, {"enabled": False}) == [
        ("write", "enabled"),
        ("close users",),
    ]
    assert await does("PATCH", path, {"models": ["model-1"]}) == [
        ("write", "models"),
        ("close users",),
    ]
    assert await does("PATCH", path, {"models": ["model-1", "model-3"], "name": "Newer"}) == [
        ("reserve",),
        *_checks(URL, KEY, "model-3"),
        ("write if unchanged", "models,name"),
        ("close users",),
    ]
    assert await does("POST", f"{path}/models", {"model": "model-4"}) == [
        ("reserve",),
        *_checks(URL, KEY, "model-4"),
        ("write if unchanged", "models"),
        ("close users",),
    ]
    world.owned.checks.clear()
    assert await does("PATCH", path, {"api_key": NEW_KEY}) == [
        ("reserve",),
        *_checks(URL, NEW_KEY, "model-1", "model-3", "model-4"),
        ("write if unchanged", "api_key_ciphertext"),
        ("close users",),
    ]
    # The key that is saved, entered with a new Base URL, is sent there and written no second time.
    assert await does("PATCH", path, {"api_key": NEW_KEY, "base_url": NEW_URL}) == [
        ("reserve",),
        *_checks(NEW_URL, NEW_KEY, "model-1", "model-3", "model-4"),
        ("write if unchanged", "base_url"),
        ("close users",),
    ]
    # Neither of these can leave a process on an older state, and neither looks for one.
    assert await does("POST", f"{path}/recheck", {"model": "model-1"}) == [
        ("reserve",),
        *_checks(NEW_URL, NEW_KEY, "model-1"),
        ("write if unchanged", ""),
    ]
    listings.answers["model-1"] = _DECLARED
    assert await does("POST", f"{path}/refresh-efforts") == [
        ("reserve",),
        ("write if unchanged", ""),
    ]
    saved = {"base_url": NEW_URL, "connection_id": connection}
    assert await does("POST", f"{OWNED}/discover-models", saved) == [
        ("reserve",),
        ("list models", f"{NEW_URL}/models", NEW_KEY),
    ]
    assert await does("DELETE", path) == [("delete",), ("close users",)]


async def test_what_saves_of_provided_connections_do_and_in_which_order(world: _World) -> None:
    async def does(method: str, path: str, body: Any = None) -> Journal:
        world.journal.clear()
        response = await world.call(method, path, body)
        assert response.status_code < 300, response.text
        return list(world.journal)

    def lists(url: str, key: str) -> tuple[str, ...]:
        return ("list models", f"{url}/models", key)

    assert await does("POST", PROVIDED, _new(PROVIDED)) == [
        lists(URL, KEY),
        *_checks(URL, KEY, "model-1", "model-2"),
        ("create",),
        ("write prices",),
        ("audit", "create"),
    ]
    [connection] = world.provided.rows
    path = f"{PROVIDED}/{connection}"
    # Nothing to write is written nowhere, and the processes are looked for all the same.
    assert await does("PATCH", path, {}) == [("close users",)]
    assert await does("PATCH", path, {"api_key": KEY}) == [("close users",)]
    assert await does("PATCH", path, {"name": "New", "enabled": True}) == [
        ("write", "enabled,name"),
        ("close users",),
        ("audit", "enable"),
        ("audit", "update"),
    ]
    assert await does("PATCH", path, {"enabled": False}) == [
        ("write", "enabled"),
        ("close users",),
        ("audit", "disable"),
    ]
    world.provider.listing = ["model-2", "model-3"]
    assert await does("PATCH", path, {"api_key": NEW_KEY, "enabled": True, "name": "Newer"}) == [
        lists(URL, NEW_KEY),
        *_checks(URL, NEW_KEY, "model-2", "model-3"),
        ("write if unchanged", "api_key_ciphertext,enabled,models,name"),
        ("write prices",),
        ("close users",),
        ("audit", "rotate_key"),
        ("audit", "enable"),
        ("audit", "update"),
    ]
    assert world.audit[-1]["details"] == {
        "connection_id": connection,
        "name": "Newer",
        "changed": ["models", "name"],
    }
    assert await does("PATCH", path, {"api_key": NEW_KEY, "base_url": NEW_URL}) == [
        lists(NEW_URL, NEW_KEY),
        *_checks(NEW_URL, NEW_KEY, "model-2", "model-3"),
        ("write if unchanged", "base_url"),
        ("write prices",),
        ("close users",),
        ("audit", "update"),
    ]
    # Reading the models again looks for no process, and records only a list that changed.
    assert await does("POST", f"{path}/refresh-models") == [
        lists(NEW_URL, NEW_KEY),
        ("write prices",),
    ]
    world.provider.listing = ["model-2", "model-4"]
    assert await does("POST", f"{path}/refresh-models") == [
        lists(NEW_URL, NEW_KEY),
        *_checks(NEW_URL, NEW_KEY, "model-4"),
        ("write if unchanged", "models"),
        ("write prices",),
        ("audit", "update"),
    ]
    notes = {"notes": {"model-2": {"description": "Fast"}}}
    assert await does("PUT", f"{path}/model-notes", notes) == [
        ("write notes",),
        ("audit", "update"),
    ]
    assert await does("PUT", f"{path}/model-notes", notes) == []
    assert await does("DELETE", path) == [("delete",), ("close users",), ("audit", "delete")]


async def test_what_is_logged_when_processes_are_closed(world: _World, caplog: Any) -> None:
    owned, provided = await world.add(OWNED), await world.add(PROVIDED)
    caplog.set_level("INFO")
    for side, connection in ((OWNED, owned), (PROVIDED, provided)):
        for ended in (EndedResidencies(), EndedResidencies([_closed("a")], [_closed("b")])):
            world.ended = ended
            await world.call("PATCH", f"{side}/{connection}", {"enabled": side == PROVIDED})
    logged = [
        (record.name, record.levelname, record.message, record.connection_id, record.count,
         record.stopping, getattr(record, "user_id", None))
        for record in caplog.records
        if "residencies_released" in record.message
    ]  # fmt: skip
    assert logged == [
        (
            "cloud_agent.application.model_connections",
            "INFO",
            "agent_model_connection_residencies_released",
            owned,
            1,
            1,
            OWNER,
        ),
        (
            "cloud_agent.application.operator_models",
            "INFO",
            "agent_operator_model_connection_residencies_released",
            provided,
            1,
            1,
            None,
        ),
    ]


def _closed(thread: str) -> dict[str, Any]:
    return {"thread_id": thread, "generation": 1, "host": "gone", "attempt_id": 1, "job_id": "j"}


# -- the deployment's key --------------------------------------------------------------------


async def test_no_answer_log_line_or_audit_row_holds_a_key_of_the_deployment(
    world: _World, caplog: Any
) -> None:
    """Every route, when it works and when each thing it depends on fails."""
    caplog.set_level("DEBUG")
    connection = await world.add(PROVIDED, "Mine", "old-model")
    path = f"{PROVIDED}/{connection}"
    requests: list[tuple[str, str, Any]] = [
        ("GET", PROVIDED, None),
        ("POST", PROVIDED, _new(PROVIDED, "Second")),
        ("POST", PROVIDED, {**_new(PROVIDED, "Second"), "base_url": f"https://{KEY}@x.example"}),
        ("PATCH", path, {"api_key": NEW_KEY}),
        ("PATCH", path, {"api_key": f"{NEW_KEY} with spaces"}),
        ("PATCH", path, {"api_key": KEY, "base_url": NEW_URL}),
        ("POST", f"{path}/refresh-models", None),
        ("PUT", f"{path}/model-notes", {"notes": {"model-1": {"description": "Fast"}}}),
    ]
    failed = found(FAILED, FAILED)
    circumstances: list[Callable[[], Any]] = [
        lambda: None,
        lambda: setattr(world.provider, "listing", 401),
        lambda: setattr(world.provider, "listing", 500),
        lambda: world.provider.facts.update({"model-1": failed, "model-2": failed}),
        lambda: setattr(world.provided, "moved_during_verification", True),
        lambda: world.without_cipher(PROVIDED),
    ]
    answers = []
    for change in circumstances:
        change()
        for method, where, body in requests:
            response = await world.call(method, where, body)
            answers.append(f"{response.status_code} {response.headers} {response.text}")
            if response.status_code == 201:
                del world.provided.rows[response.json()["id"]]
        world.provider.listing = ["model-1", "model-2"]
    answers.append((await world.call("DELETE", path)).text)

    statuses = {answer[:3] for answer in answers}
    assert {"200", "201", "409", "422", "503"} <= statuses
    recorded = json.dumps(world.audit, default=str)
    logged = "".join(f"{record.getMessage()} {vars(record)}" for record in caplog.records)
    assert logged and recorded
    for key in (KEY, NEW_KEY):
        assert key not in "".join(answers)
        assert key not in recorded
        assert key not in logged
        assert key not in str(world.provided.rows)
    # The provider alone was sent them.
    assert {KEY, NEW_KEY} <= {part for entry in world.journal for part in entry}
