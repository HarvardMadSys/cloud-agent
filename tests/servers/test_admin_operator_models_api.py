"""Admin routes for the models a deployment provides: what the key lists, verified, audited."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

from cloud_agent.api import admin_operator_models
from cloud_agent.api.deps import get_storage
from cloud_agent.application.models import operator_model_connections
from cloud_agent.application.models.model_connection_check import (
    CheckResult,
    CheckStop,
    ListedModel,
)
from cloud_agent.application.models.model_connection_save import (
    VerificationRefused,
    VerificationTimedOut,
)
from cloud_agent.application.models.model_connection_status import verification_status
from cloud_agent.application.models.model_connections import operator_connection_cipher
from cloud_agent.domain.model_connections import (
    ModelConnectionConflict,
    ModelConnectionModelTaken,
    taken_model,
)
from cloud_agent.domain.residency import EndedResidencies
from cloud_agent_shared.model_connections import MAX_MODELS

pytestmark = pytest.mark.asyncio

ADMIN = {"Authorization": "Bearer operator-models-admin"}
PATH = "/admin/agent/operator-model-connections"
_KEY = "sk-deployment-key-0123456789"
_NOW = datetime(2026, 11, 12, 9, tzinfo=UTC)
_SUPPORTED = {"protocols": {"chat_completions": {"status": "supported"}}}
_FAILED = {"protocols": {"chat_completions": {"status": "failed", "category": "auth"}}}
#: As hybridInference lists them: US dollars per million tokens.
_PRICING = {"prompt": "2.8", "completion": "8.8", "input_cache_reads": "0.8", "image": "0"}
#: The same, as stored and answered: micro-dollars per million tokens.
_PRICES = {
    "input_price": 2_800_000,
    "output_price": 8_800_000,
    "cache_read_price": 800_000,
    "cache_write_price": None,
}


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "operator-models-admin")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "operator-models-settings-root-key")


class _Repository:
    """Provided connections in memory, with the rules the Postgres one enforces."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.prices: dict[tuple[str, str], Any] = {}
        self.context_lengths: dict[tuple[str, str], int] = {}
        self.usage_rows: list[dict[str, Any]] = []
        self.released: list[str] = []
        self.relay_hosts = 1
        self.moved_during_verification = False

    async def list_operator_connections(self):
        return [row for row in self.rows.values() if row["deleted_at"] is None]

    async def get_operator_connection(self, *, connection_id):
        return self.rows.get(connection_id)

    async def create_operator_connection(self, *, values):
        if any(
            row["name"].lower() == values["name"].lower()
            for row in await self.list_operator_connections()
        ):
            raise ModelConnectionConflict(values["name"])
        await self._refuse_taken(values["id"], values["models"])
        row = {
            **values,
            "model_checks": {m: {**r, "revision": 1} for m, r in values["model_checks"].items()},
            "model_notes": {},
            "enabled": False,
            "config_revision": 1,
            "credential_revision": 1,
            "key_refused_at": None,
            "created_at": _NOW,
            "updated_at": _NOW,
            "deleted_at": None,
        }
        self.rows[row["id"]] = row
        return row

    async def update_operator_connection(self, *, connection_id, changes):
        row = self.rows[connection_id]
        assert set(changes) <= {"name", "models", "enabled"}, changes
        if changes.get("enabled") is False and row["enabled"]:
            row["credential_revision"] += 1
        if "models" in changes:
            assert set(changes["models"]) <= set(row["models"]), "an unverified edit only shrinks"
            row["model_checks"] = {
                m: r for m, r in row["model_checks"].items() if m in changes["models"]
            }
            self._forget(connection_id, changes["models"])
        row.update(changes)
        return row

    async def commit_verified_operator_update(
        self, *, connection_id, expected, changes, model_checks
    ):
        assert set(changes) <= {"name", "models", "enabled", "base_url", "api_key_ciphertext"}
        if self.moved_during_verification:
            return None
        row = self.rows[connection_id]
        await self._refuse_taken(connection_id, set(changes.get("models", ())) - set(row["models"]))
        endpoint = "base_url" in changes or "api_key_ciphertext" in changes
        if endpoint:
            row["config_revision"] += 1
        if "base_url" in changes or (changes.get("enabled") is False and row["enabled"]):
            row["credential_revision"] += 1
        if "api_key_ciphertext" in changes:
            row["key_refused_at"] = None
        row.update(changes)
        row["model_checks"] = {
            m: {**r, "revision": row["config_revision"]} for m, r in model_checks.items()
        }
        if "models" in changes:
            self._forget(connection_id, changes["models"])
        return row

    async def _refuse_taken(self, connection_id: str, models) -> None:
        rows = await self.list_operator_connections()
        taken = taken_model(list(models), rows, other_than=connection_id)
        if taken is not None:
            raise ModelConnectionModelTaken(*taken)

    def _forget(self, connection_id: str, models: list[str]) -> None:
        for key in [key for key in self.prices if key[0] == connection_id]:
            if key[1] not in models:
                del self.prices[key]
        row = self.rows[connection_id]
        row["model_notes"] = {m: n for m, n in row["model_notes"].items() if m in models}

    async def set_operator_model_notes(self, *, connection_id, notes):
        row = self.rows[connection_id]
        if row["deleted_at"] is not None:
            return None
        row["model_notes"] = {m: dict(n) for m, n in notes.items() if m in row["models"]}
        return row

    async def delete_operator_connection(self, *, connection_id):
        row = self.rows[connection_id]
        row.update(deleted_at=_NOW, enabled=False, api_key_ciphertext=None, model_notes={})
        return row

    async def model_relay_host_count(self):
        return self.relay_hosts

    async def operator_prices(self, *, connection_ids):
        found: dict[str, dict[str, Any]] = {cid: {} for cid in connection_ids}
        for (cid, model), prices in self.prices.items():
            if cid in found:
                found[cid][model] = prices
        return found

    async def set_operator_prices(self, *, connection_id, prices, context_lengths):
        listed = self.rows[connection_id]["models"]
        for model, price in prices.items():
            if price is None:
                self.prices.pop((connection_id, model), None)
            elif model in listed:
                self.prices[(connection_id, model)] = price
            if context_lengths.get(model) is None:
                self.context_lengths.pop((connection_id, model), None)
            elif model in listed:
                self.context_lengths[(connection_id, model)] = context_lengths[model]

    async def operator_usage(self, *, connection_id, start, end, limit):
        return [row for row in self.usage_rows if start <= row["day"] <= end][:limit]

    async def end_stale_residencies(self, *, connection_id):
        self.released.append(connection_id)
        return EndedResidencies()


class _Accounts:
    emails: ClassVar[dict[str, str]] = {"01HZXACCOUNTAAAAAAAAAAAAAAA": "a@example.edu"}

    async def account_emails(self, account_ids):
        return {aid: self.emails[aid] for aid in account_ids if aid in self.emails}


def _listing(*models: str, pricing: dict[str, Any] | None = _PRICING) -> list[ListedModel]:
    return [ListedModel(model, pricing) for model in models]


class _Harness:
    def __init__(self, monkeypatch) -> None:
        self.repository = _Repository()
        self.audit: list[dict[str, Any]] = []
        self.listed: list[dict[str, Any]] = []
        self.verified: list[dict[str, Any]] = []
        self.results: dict[str, dict[str, Any]] = {}
        self.listing: list[ListedModel] | CheckStop = _listing("model-1", "model-2")
        self.timeout = False
        #: Run while the provider is being asked.
        self.during: Any = None
        harness = self

        class Audit:
            async def record_admin_action(self, **row):
                harness.audit.append(row)
                return len(harness.audit)

        self.store = SimpleNamespace(
            operator_models=self.repository,
            residency=self.repository,
            audit=Audit(),
            local_accounts=_Accounts(),
            host_pool=SimpleNamespace(),
        )

        async def discover_listing(*, base_url, api_key):
            harness.listed.append({"base_url": base_url, "api_key": api_key})
            if isinstance(harness.listing, CheckStop):
                raise harness.listing
            return list(harness.listing)

        async def verify_endpoint(*, base_url, api_key, models, every=True):
            assert every is False, "a provided connection keeps what some agent can use"
            harness.verified.append({"base_url": base_url, "api_key": api_key, "models": models})
            if harness.during is not None:
                during, harness.during = harness.during, None
                await during()
            if harness.timeout:
                raise VerificationTimedOut
            results = {model: harness.results.get(model, _SUPPORTED) for model in models}
            statuses = [verification_status(model, results[model]) for model in models]
            if all(not status["runtimes"] for status in statuses):
                raise VerificationRefused(statuses, results)
            return results

        monkeypatch.setattr(operator_model_connections, "discover_listing", discover_listing)
        monkeypatch.setattr(operator_model_connections, "verify_endpoint", verify_endpoint)
        self.app = FastAPI()
        use_services(self.app)
        self.app.include_router(admin_operator_models.router)
        self.app.dependency_overrides[get_storage] = lambda: self.store

    async def call(self, method: str, path: str = "", *, headers=ADMIN, **kwargs):
        transport = ASGITransport(app=self.app)
        async with AsyncClient(transport=transport, base_url="http://admin") as client:
            return await client.request(method, PATH + path, headers=headers, **kwargs)

    async def create(self, **changes):
        body = {
            "name": "Provider",
            "base_url": "https://provider.example/v1/",
            "api_key": _KEY,
            **changes,
        }
        return await self.call("POST", json=body)

    def actions(self) -> list[str]:
        return [row["action"] for row in self.audit]


@pytest.fixture
def admin(monkeypatch) -> _Harness:
    return _Harness(monkeypatch)


async def _created(admin: _Harness, **changes) -> dict[str, Any]:
    response = await admin.create(**changes)
    assert response.status_code == 201, response.text
    return response.json()


async def _enabled(admin: _Harness) -> dict[str, Any]:
    """A new connection is enabled with nothing else to set."""
    view = await _created(admin)
    response = await admin.call("PATCH", f"/{view['id']}", json={"enabled": True})
    assert response.status_code == 200, response.text
    assert response.json()["enabled"] is True
    assert admin.actions()[-1] == "agent.operator_model_connection.enable"
    # Enabling reads nothing from the provider.
    assert len(admin.listed) == len(admin.verified) == 1
    admin.audit.clear()
    admin.listed.clear()
    admin.verified.clear()
    admin.repository.released.clear()
    return response.json()


# -- who ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ""),
        ("DELETE", "/x"),
        ("PUT", "/x/model-notes"),
    ],
)
async def test_every_route_is_an_administrators(admin, method, path) -> None:
    response = await admin.call(method, path, headers={}, json={})
    assert response.status_code in (401, 403)
    assert admin.repository.rows == {} and admin.audit == [] and admin.listed == []


# -- saving ------------------------------------------------------------------------


async def test_a_connection_lists_what_its_key_lists_verified_disabled_and_keyless(
    admin,
) -> None:
    response = await admin.create()
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    view = response.json()
    assert view["id"].startswith("oconn_") and view["enabled"] is False
    assert view["base_url"] == "https://provider.example/v1"
    # The provider's listing for this key, in its order, with the prices it gives.
    assert view["models"] == ["model-1", "model-2"]
    assert view["prices"] == {"model-1": _PRICES, "model-2": _PRICES}
    assert [status["status"] for status in view["model_status"]] == ["ready", "ready"]
    # Nothing is chosen or limited per connection any more.
    assert not {
        "default_model",
        "is_default",
        "end_user_header",
        "user_concurrency",
        "user_daily_budget_microusd",
        "terms",
    } & set(view)
    # Listed and verified with exactly what would be saved, before anything was.
    assert admin.listed == [{"base_url": "https://provider.example/v1", "api_key": _KEY}]
    assert admin.verified == [
        {
            "base_url": "https://provider.example/v1",
            "api_key": _KEY,
            "models": ["model-1", "model-2"],
        }
    ]
    # The key is stored encrypted, in the provided connections' own domain, and answered nowhere.
    stored = admin.repository.rows[view["id"]]["api_key_ciphertext"]
    assert _KEY not in stored and operator_connection_cipher().decrypt(stored) == _KEY
    assert _KEY not in response.text and "api_key" not in view
    listed = await admin.call("GET")
    assert _KEY not in listed.text and "ciphertext" not in listed.text
    assert admin.actions() == ["agent.operator_model_connection.create"]
    assert admin.audit[0]["details"]["models"] == ["model-1", "model-2"]
    assert _KEY not in json.dumps(admin.audit, default=str)
    # The list says whether any host reaches the relay.
    assert listed.json()["relay_hosts"] == 1
    admin.repository.relay_hosts = 0
    assert (await admin.call("GET")).json()["relay_hosts"] == 0


async def test_a_model_listed_without_prices_is_kept_and_recorded_by_tokens(admin) -> None:
    admin.listing = [ListedModel("model-1", _PRICING), ListedModel("model-2", None)]
    view = await _created(admin)
    assert view["models"] == ["model-1", "model-2"]
    assert view["prices"] == {"model-1": _PRICES}


async def test_a_model_no_agent_can_use_is_kept_and_offered_to_nobody(admin) -> None:
    admin.results["model-2"] = _FAILED
    view = await _created(admin)
    assert view["models"] == ["model-1", "model-2"]
    statuses = {status["model"]: status["status"] for status in view["model_status"]}
    assert statuses == {"model-1": "ready", "model-2": "failed"}


async def test_a_key_none_of_whose_models_an_agent_can_use_saves_nothing(admin) -> None:
    admin.results["model-1"] = admin.results["model-2"] = _FAILED
    response = await admin.create()
    assert response.status_code == 422
    error = response.json()["detail"]["error"]
    assert error["type"] == "model_connection_verification_failed"
    assert {status["model"]: status["status"] for status in error["models"]} == {
        "model-1": "failed",
        "model-2": "failed",
    }
    assert admin.repository.rows == {} and admin.audit == []


@pytest.mark.parametrize(
    ("listing", "error_type"),
    [
        (CheckStop("auth", http_status=401), "operator_model_listing_failed"),
        ([], "operator_model_listing_empty"),
        (
            _listing(*(f"model-{n}" for n in range(MAX_MODELS + 1))),
            "operator_model_listing_too_long",
        ),
    ],
)
async def test_a_listing_that_names_no_usable_set_saves_nothing(admin, listing, error_type) -> None:
    admin.listing = listing
    response = await admin.create()
    assert response.status_code == 422
    assert response.json()["detail"]["error"]["type"] == error_type
    assert _KEY not in response.text
    # Refused before any model was verified.
    assert admin.verified == [] and admin.repository.rows == {} and admin.audit == []


async def test_a_listing_of_exactly_the_most_models_is_saved(admin) -> None:
    admin.listing = _listing(*(f"model-{n}" for n in range(MAX_MODELS)))
    assert len((await _created(admin))["models"]) == MAX_MODELS


async def test_a_verification_that_outlasts_its_bound_saves_nothing(admin) -> None:
    admin.timeout = True
    assert (await admin.create()).status_code == 504
    assert admin.repository.rows == {}


@pytest.mark.parametrize(
    "fields",
    [
        {"base_url": "http://provider.example/v1"},
        {"base_url": "https://provider.example:8443/v1"},
        {"api_key": "has space"},
        # What an administrator no longer chooses is refused, not ignored.
        {"default_model": "model-1"},
    ],
)
async def test_what_could_not_be_a_connection_is_refused_before_any_provider_call(
    admin, fields
) -> None:
    response = await admin.create(**fields)
    assert response.status_code == 422
    assert response.json()["error"]["type"] == "invalid_model_connection"
    # Which field, never what was sent.
    assert _KEY not in response.text and "has space" not in response.text
    assert admin.listed == [] and admin.verified == [] and admin.repository.rows == {}


async def test_a_taken_name_is_refused_before_any_provider_call(admin) -> None:
    await _created(admin)
    admin.listed.clear()
    admin.verified.clear()
    response = await admin.create(name="provider")
    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "operator_model_connection_name_taken"
    assert admin.listed == [] and admin.verified == []


async def test_a_model_another_provided_connection_lists_is_refused(admin) -> None:
    first = await _created(admin)
    admin.verified.clear()
    admin.listing = _listing("model-9", "model-2")
    taken = await admin.create(name="Second")
    # Refused before anything is verified, naming the model and its connection.
    assert taken.status_code == 409, taken.text
    error = taken.json()["detail"]["error"]
    assert error["type"] == "operator_model_model_taken"
    assert error["taken"] == {"model": "model-2", "connection": first["name"]}
    assert admin.verified == [] and len(admin.repository.rows) == 1

    admin.listing = _listing("model-9")
    second = await _created(admin, name="Second")
    # A refresh, or a new key, that would add a taken model changes nothing.
    admin.listing = _listing("model-9", "model-1")
    refreshed = await admin.call("POST", f"/{second['id']}/refresh-models")
    rotated = await admin.call(
        "PATCH", f"/{second['id']}", json={"api_key": "sk-other-deployment-key"}
    )
    for response in (refreshed, rotated):
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["error"]["taken"]["model"] == "model-1"
    assert admin.repository.rows[second["id"]]["models"] == ["model-9"]
    # Its own models are never "taken" from itself.
    admin.listing = _listing("model-1", "model-2")
    again = await admin.call("POST", f"/{first['id']}/refresh-models")
    assert again.status_code == 200, again.text


@pytest.mark.parametrize("save", ["create", "refresh", "rotate"])
async def test_a_model_another_save_took_meanwhile_is_refused_at_the_write(admin, save) -> None:
    admin.listing = _listing("model-1")
    own = await _created(admin)

    async def overtaken():
        admin.listing = _listing("model-9")
        await _created(admin, name="Other")

    admin.listing = _listing("model-1", "model-9") if save != "create" else _listing("model-9")
    admin.during = overtaken
    if save == "create":
        late = await admin.create(name="Late")
    elif save == "refresh":
        late = await admin.call("POST", f"/{own['id']}/refresh-models")
    else:
        late = await admin.call(
            "PATCH", f"/{own['id']}", json={"api_key": "sk-other-deployment-key"}
        )

    assert late.status_code == 409, late.text
    error = late.json()["detail"]["error"]
    assert error["type"] == "operator_model_model_taken"
    assert error["taken"] == {"model": "model-9", "connection": "Other"}
    assert [row["models"] for row in admin.repository.rows.values()] == [["model-1"], ["model-9"]]


async def test_the_master_switch_stops_saving_and_enabling(admin, monkeypatch) -> None:
    view = await _created(admin)
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "false")
    assert (await admin.create(name="Another")).status_code == 403
    assert (await admin.call("PATCH", f"/{view['id']}", json={"enabled": True})).status_code == 403
    assert (await admin.call("POST", f"/{view['id']}/refresh-models")).status_code == 403
    listed = (await admin.call("GET")).json()
    assert listed["feature_enabled"] is False
    # Removing it still works.
    assert (await admin.call("DELETE", f"/{view['id']}")).status_code == 204


# -- editing -----------------------------------------------------------------------


async def test_a_rename_calls_no_provider_and_closes_nothing_it_need_not(admin) -> None:
    view = await _enabled(admin)
    response = await admin.call(
        "PATCH", f"/{view['id']}", json={"name": "Renamed", "base_url": view["base_url"]}
    )
    assert response.json()["name"] == "Renamed"
    assert admin.listed == [] and admin.verified == []
    assert admin.repository.rows[view["id"]]["credential_revision"] == 1
    assert admin.audit[-1]["action"] == "agent.operator_model_connection.update"
    assert admin.audit[-1]["details"]["changed"] == ["name"]


async def test_rotating_the_key_follows_its_listing_and_keeps_running_processes(admin) -> None:
    view = await _enabled(admin)
    # The new key lists one more model, and one fewer.
    admin.listing = _listing("model-2", "model-3")
    response = await admin.call(
        "PATCH", f"/{view['id']}", json={"api_key": "sk-new-deployment-key"}
    )
    assert response.status_code == 200
    assert admin.listed == [
        {"base_url": "https://provider.example/v1", "api_key": "sk-new-deployment-key"}
    ]
    # A new key verifies every model it lists.
    assert admin.verified == [
        {
            "base_url": "https://provider.example/v1",
            "api_key": "sk-new-deployment-key",
            "models": ["model-2", "model-3"],
        }
    ]
    view = response.json()
    assert view["models"] == ["model-2", "model-3"]
    assert view["prices"] == {"model-2": _PRICES, "model-3": _PRICES}
    row = admin.repository.rows[view["id"]]
    assert (
        operator_connection_cipher().decrypt(row["api_key_ciphertext"]) == "sk-new-deployment-key"
    )
    # No process holds the key, so the revision a residency is bound to does not move.
    assert row["credential_revision"] == 1 and row["config_revision"] == 2
    assert admin.actions() == [
        "agent.operator_model_connection.rotate_key",
        "agent.operator_model_connection.update",
    ]
    assert admin.audit[0]["details"]["api_key"] == "[redacted]"
    assert admin.audit[1]["details"]["changed"] == ["models"]
    assert "sk-new-deployment-key" not in json.dumps(admin.audit, default=str)
    assert "sk-new-deployment-key" not in response.text


async def test_re_entering_the_stored_key_rotates_nothing(admin) -> None:
    view = await _enabled(admin)
    response = await admin.call("PATCH", f"/{view['id']}", json={"api_key": _KEY})
    assert response.status_code == 200
    assert admin.listed == [] and admin.verified == [] and admin.audit == []


@pytest.mark.parametrize("changes", [{}])
async def test_a_new_base_url_without_the_key_calls_no_provider_and_saves_nothing(
    admin, changes
) -> None:
    view = await _enabled(admin)
    before = json.dumps(admin.repository.rows[view["id"]], default=str, sort_keys=True)
    response = await admin.call(
        "PATCH", f"/{view['id']}", json={"base_url": "https://other.example/v1", **changes}
    )
    assert response.status_code == 422
    error = response.json()["detail"]["error"]
    assert error["type"] == "operator_model_connection_key_required"
    assert "API key" in error["message"]
    # The stored key goes to no endpoint it was not saved with.
    assert admin.listed == [] and admin.verified == []
    assert json.dumps(admin.repository.rows[view["id"]], default=str, sort_keys=True) == before
    assert admin.audit == [] and admin.repository.released == []


async def test_a_new_base_url_with_the_key_entered_again_is_listed_and_closes_processes(
    admin,
) -> None:
    view = await _enabled(admin)
    response = await admin.call(
        "PATCH", f"/{view['id']}", json={"base_url": "https://other.example/v1", "api_key": _KEY}
    )
    assert response.status_code == 200, response.text
    assert admin.listed == [{"base_url": "https://other.example/v1", "api_key": _KEY}]
    assert admin.verified[0]["base_url"] == "https://other.example/v1"
    assert admin.verified[0]["api_key"] == _KEY
    row = admin.repository.rows[view["id"]]
    assert row["base_url"] == "https://other.example/v1"
    assert row["credential_revision"] == 2
    assert admin.repository.released == [view["id"]]
    # The same key entered again moves the endpoint and rotates nothing.
    assert "agent.operator_model_connection.rotate_key" not in admin.actions()


async def test_a_key_whose_listing_cannot_be_read_changes_nothing(admin) -> None:
    view = await _enabled(admin)
    before = json.dumps(admin.repository.rows[view["id"]], default=str, sort_keys=True)
    admin.listing = CheckStop("auth", http_status=401)
    response = await admin.call("PATCH", f"/{view['id']}", json={"api_key": "sk-wrong-key"})
    assert response.status_code == 422
    assert response.json()["detail"]["error"]["type"] == "operator_model_listing_failed"
    assert json.dumps(admin.repository.rows[view["id"]], default=str, sort_keys=True) == before
    assert admin.verified == [] and admin.audit == []


@pytest.mark.parametrize("field", ["models"])
async def test_an_edit_cannot_choose_models_or_a_default(admin, field) -> None:
    view = await _created(admin)
    value = ["model-1"] if field == "models" else "model-1" if field == "default_model" else True
    response = await admin.call("PATCH", f"/{view['id']}", json={field: value})
    assert response.status_code == 422


async def test_an_edit_overtaken_by_another_saves_nothing(admin) -> None:
    view = await _enabled(admin)
    admin.repository.moved_during_verification = True
    response = await admin.call(
        "PATCH", f"/{view['id']}", json={"api_key": "sk-new-deployment-key"}
    )
    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "operator_model_connection_changed"
    assert admin.audit == []


# -- refreshing --------------------------------------------------------------------


async def test_refreshing_follows_the_listing_and_verifies_only_what_it_added(admin) -> None:
    view = await _enabled(admin)
    admin.listing = [
        ListedModel("model-1", {"prompt": "1", "completion": "2"}),
        ListedModel("model-3", _PRICING),
    ]
    response = await admin.call("POST", f"/{view['id']}/refresh-models")
    assert response.status_code == 200, response.text
    # With the stored key, at the stored Base URL.
    assert admin.listed == [{"base_url": "https://provider.example/v1", "api_key": _KEY}]
    assert admin.verified == [
        {"base_url": "https://provider.example/v1", "api_key": _KEY, "models": ["model-3"]}
    ]
    refreshed = response.json()
    assert refreshed["models"] == ["model-1", "model-3"]
    statuses = {status["model"]: status["status"] for status in refreshed["model_status"]}
    assert statuses == {"model-1": "ready", "model-3": "ready"}
    # Every model's prices are read again; a removed model's go with it.
    assert refreshed["prices"] == {
        "model-1": {
            "input_price": 1_000_000,
            "output_price": 2_000_000,
            "cache_read_price": None,
            "cache_write_price": None,
        },
        "model-3": _PRICES,
    }
    assert refreshed["enabled"] is True
    # The key and the Base URL did not change, so no running process is closed.
    row = admin.repository.rows[view["id"]]
    assert (row["credential_revision"], row["config_revision"]) == (1, 1)
    assert admin.actions() == ["agent.operator_model_connection.update"]
    assert admin.audit[0]["details"]["changed"] == ["models"]


async def test_every_read_of_the_listing_keeps_each_models_context_size(admin) -> None:
    admin.listing = [
        ListedModel("model-1", _PRICING, 200_000),
        # Listed without prices, or without a size.
        ListedModel("model-2", None, 131_072),
        ListedModel("model-3", _PRICING),
    ]
    view = (await admin.create()).json()
    assert admin.repository.context_lengths == {
        (view["id"], "model-1"): 200_000,
        (view["id"], "model-2"): 131_072,
    }
    # Read models again: the listing's new answer replaces the last one's.
    admin.listing = [
        ListedModel("model-1", _PRICING, 1_000_000),
        ListedModel("model-2", None),
        ListedModel("model-3", _PRICING, 32_768),
    ]
    refreshed = await admin.call("POST", f"/{view['id']}/refresh-models")
    assert refreshed.status_code == 200, refreshed.text
    assert admin.repository.context_lengths == {
        (view["id"], "model-1"): 1_000_000,
        (view["id"], "model-3"): 32_768,
    }
    # So does a new key's.
    admin.listing = [ListedModel("model-1", _PRICING, 400_000)]
    rotated = await admin.call("PATCH", f"/{view['id']}", json={"api_key": "another-key"})
    assert rotated.status_code == 200, rotated.text
    assert admin.repository.context_lengths[(view["id"], "model-1")] == 400_000


async def test_refreshing_an_unchanged_listing_changes_nothing_but_prices(admin) -> None:
    view = await _enabled(admin)
    admin.listing = _listing("model-1", "model-2", pricing=None)
    response = await admin.call("POST", f"/{view['id']}/refresh-models")
    assert response.status_code == 200
    assert response.json()["models"] == ["model-1", "model-2"]
    assert response.json()["prices"] == {}
    assert admin.verified == [] and admin.audit == []


_APIS = ("chat_completions", "responses", "anthropic_messages")


def _facts(chat: str, *others: str) -> dict[str, Any]:
    """What a check of each API found; without the others, they are missing."""
    found = dict(zip(_APIS, (chat, *(others or ["endpoint_missing"] * 2)), strict=False))
    return {
        "checked_at": "2026-11-12T09:00:00+00:00",
        "protocols": {
            protocol: {"status": CheckResult(protocol, category).status, "category": category}
            for protocol, category in found.items()
        },
    }


async def test_refreshing_checks_again_only_what_could_not_finish(admin) -> None:
    unfinished = ("too_slow", "unreachable", "rate_limited")
    refused = ("request_rejected", "auth")
    admin.listing = _listing("works", *refused, "partly", *unfinished)
    admin.results = {
        "works": _facts("supported"),
        "partly": _facts("supported", "too_slow"),
        **{category: _facts(category) for category in (*refused, *unfinished)},
    }
    view = (await admin.create()).json()
    admin.verified.clear()

    # This time one more is finished, and the provider is slow for the rest.
    admin.results = {
        "partly": _facts("too_slow", "supported"),
        "too_slow": _facts("supported"),
        "unreachable": _facts("too_slow"),
        "rate_limited": _facts("request_rejected"),
    }
    response = await admin.call("POST", f"/{view['id']}/refresh-models")
    assert response.status_code == 200, response.text
    # Those no agent can use come first, and of them those there was no time for.
    assert [call["models"] for call in admin.verified] == [[*unfinished, "partly"]]
    found = {status["model"]: status for status in response.json()["model_status"]}
    assert [m for m, status in found.items() if status["status"] == "ready"] == [
        "works",
        "partly",
        "too_slow",
    ]
    assert found["unreachable"]["category"] == "too_slow"
    assert found["rate_limited"]["category"] == "request_rejected"
    # An unfinished check takes nothing away from what an earlier one found.
    assert {api["status"] for api in found["partly"]["protocols"].values()} == {"supported"}

    admin.verified.clear()
    await admin.call("POST", f"/{view['id']}/refresh-models")
    assert [call["models"] for call in admin.verified] == [["unreachable"]]


async def test_a_refresh_stands_when_nothing_more_could_be_checked(admin) -> None:
    admin.results = {"model-2": _facts("too_slow", "too_slow")}
    view = (await admin.create()).json()
    admin.verified.clear()
    admin.listing = _listing("model-1", "model-2", pricing=None)
    response = await admin.call("POST", f"/{view['id']}/refresh-models")
    assert response.status_code == 200, response.text
    assert [call["models"] for call in admin.verified] == [["model-2"]]
    assert response.json()["prices"] == {}
    statuses = {s["model"]: s["status"] for s in response.json()["model_status"]}
    assert statuses == {"model-1": "ready", "model-2": "failed"}


async def test_a_refresh_keeps_every_api_that_worked(admin) -> None:
    admin.listing = _listing("model-1")
    admin.results = {"model-1": _facts("supported", "supported", "upstream_error")}
    view = (await admin.create()).json()
    for chat in ("no_tool_call", "auth", "too_slow"):
        admin.results = {"model-1": _facts(chat, "supported", "supported")}
        response = await admin.call("POST", f"/{view['id']}/refresh-models")
        assert response.status_code == 200, response.text
        [status] = response.json()["model_status"]
        found = {name: api["status"] for name, api in status["protocols"].items()}
        assert found == dict.fromkeys(_APIS, "supported"), chat
        admin.repository.rows[view["id"]]["model_checks"]["model-1"]["protocols"][
            "anthropic_messages"
        ] = {"status": "failed", "category": "upstream_error"}


async def test_an_old_model_that_works_again_saves_no_new_one_that_does_not(admin) -> None:
    admin.results = {"model-2": _facts("too_slow")}
    view = (await admin.create()).json()
    before = json.dumps(admin.repository.rows[view["id"]], default=str, sort_keys=True)
    admin.listing = _listing("model-1", "model-2", "model-3")
    admin.results = {"model-2": _facts("supported"), "model-3": _facts("request_rejected")}
    response = await admin.call("POST", f"/{view['id']}/refresh-models")
    assert response.status_code == 422, response.text
    assert [model["model"] for model in response.json()["detail"]["error"]["models"]] == ["model-3"]
    assert json.dumps(admin.repository.rows[view["id"]], default=str, sort_keys=True) == before


async def test_a_refresh_whose_listing_fails_changes_nothing(admin) -> None:
    view = await _enabled(admin)
    before = json.dumps(admin.repository.rows[view["id"]], default=str, sort_keys=True)
    admin.listing = []
    response = await admin.call("POST", f"/{view['id']}/refresh-models")
    assert response.status_code == 422
    assert json.dumps(admin.repository.rows[view["id"]], default=str, sort_keys=True) == before
    assert set(admin.repository.prices) == {(view["id"], "model-1"), (view["id"], "model-2")}
    assert admin.audit == []


# -- notes -------------------------------------------------------------------------


async def test_an_administrator_describes_and_recommends_models_in_a_few_words(admin) -> None:
    view = await _enabled(admin)
    assert view["model_notes"] == {}
    response = await admin.call(
        "PUT",
        f"/{view['id']}/model-notes",
        json={
            "notes": {
                "model-1": {"description": "  Fast,\n for small edits ", "recommended": False},
                "model-2": {"description": "Strongest", "recommended": True},
            }
        },
    )
    assert response.status_code == 200, response.text
    # One line, trimmed; kept in the order the provider lists the models.
    notes = {
        "model-1": {"description": "Fast, for small edits", "recommended": False},
        "model-2": {"description": "Strongest", "recommended": True},
    }
    assert response.json()["model_notes"] == notes
    assert list(response.json()["model_notes"]) == ["model-1", "model-2"]
    assert (await admin.call("GET")).json()["connections"][0]["model_notes"] == notes
    # Nothing reaches the provider, nothing running is closed, and the change is audited.
    assert admin.listed == [] and admin.verified == [] and admin.repository.released == []
    row = admin.repository.rows[view["id"]]
    assert (row["credential_revision"], row["config_revision"]) == (1, 1)
    assert admin.actions() == ["agent.operator_model_connection.update"]
    assert admin.audit[0]["details"]["changed"] == ["model_notes"]

    # Saving the same notes again changes nothing and records nothing.
    again = await admin.call("PUT", f"/{view['id']}/model-notes", json={"notes": notes})
    assert again.status_code == 200 and again.json()["model_notes"] == notes
    assert len(admin.audit) == 1

    # Every note at once: a model left out, or given an empty note, has none.
    cleared = await admin.call(
        "PUT",
        f"/{view['id']}/model-notes",
        json={"notes": {"model-1": {"description": " ", "recommended": False}}},
    )
    assert cleared.json()["model_notes"] == {}
    assert admin.repository.rows[view["id"]]["model_notes"] == {}


@pytest.mark.parametrize(
    ("notes", "error_type"),
    [
        ({"model-9": {"description": "Fast"}}, "operator_model_note_unknown_model"),
        ({"model-1": {"description": "x" * 61}}, "invalid_model_connection"),
        ({"model-1": {"description": "Fast\u0007"}}, "invalid_model_connection"),
        ({"model-1": {"description": "\u200b"}}, "invalid_model_connection"),
        ({"model-1": {"description": "Fast \u202eEvil"}}, "invalid_model_connection"),
        ({"model-1": {"description": "Fast", "price": 1}}, "invalid_model_connection"),
    ],
)
async def test_a_note_is_a_short_line_on_a_model_the_connection_lists(
    admin, notes, error_type
) -> None:
    view = await _enabled(admin)
    response = await admin.call("PUT", f"/{view['id']}/model-notes", json={"notes": notes})
    assert response.status_code == 422, response.text
    # A route's refusal is under ``detail``; an invalid body is answered whole.
    body = response.json()
    assert body.get("detail", body)["error"]["type"] == error_type
    assert admin.repository.rows[view["id"]]["model_notes"] == {}
    assert admin.audit == []


async def test_a_model_the_key_stops_listing_takes_its_note_along(admin) -> None:
    view = await _enabled(admin)
    notes = {"model-1": {"description": "Fast"}, "model-2": {"recommended": True}}
    await admin.call("PUT", f"/{view['id']}/model-notes", json={"notes": notes})
    admin.listing = _listing("model-1", "model-3")
    refreshed = await admin.call("POST", f"/{view['id']}/refresh-models")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["model_notes"] == {
        "model-1": {"description": "Fast", "recommended": False}
    }


# -- disabling and deleting --------------------------------------------------------


async def test_disabling_and_deleting_close_running_processes(admin) -> None:
    view = await _enabled(admin)
    disabled = await admin.call("PATCH", f"/{view['id']}", json={"enabled": False})
    assert disabled.json()["enabled"] is False
    assert admin.repository.rows[view["id"]]["credential_revision"] == 2
    deleted = await admin.call("DELETE", f"/{view['id']}")
    assert deleted.status_code == 204
    assert admin.repository.released == [view["id"], view["id"]]
    # The key is erased with it, and the id reads as gone from then on.
    assert admin.repository.rows[view["id"]]["api_key_ciphertext"] is None
    assert (await admin.call("PATCH", f"/{view['id']}", json={"name": "Back"})).status_code == 404
    assert (await admin.call("GET")).json()["connections"] == []
    assert admin.actions() == [
        "agent.operator_model_connection.disable",
        "agent.operator_model_connection.delete",
    ]


@pytest.mark.parametrize("connection_id", ["mconn_" + "0" * 32, "oconn_" + "9" * 32])
async def test_an_unknown_connection_is_not_found(admin, connection_id) -> None:
    for method, path, body in (
        ("PATCH", "", {"name": "X"}),
        ("DELETE", "", None),
        ("POST", "/refresh-models", None),
        ("GET", "/usage", None),
        ("PUT", "/model-notes", {"notes": {}}),
    ):
        response = await admin.call(method, f"/{connection_id}{path}", json=body)
        assert response.status_code == 404, (method, path)
    assert admin.listed == []


_ACCOUNT = "01HZXACCOUNTAAAAAAAAAAAAAAA"


# -- usage -------------------------------------------------------------------------


async def test_usage_is_requests_tokens_and_cost_per_day_account_and_model(admin) -> None:
    view = await _created(admin)
    used = {
        "requests": 42,
        "cost_microusd": 1_250_000,
        "input_tokens": 400_000,
        "cache_read_tokens": 300_000,
        "cache_write_tokens": 0,
        "output_tokens": 9_000,
        "estimated_requests": 2,
    }
    admin.repository.usage_rows = [
        {"day": date(2026, 11, 11), "user_id": _ACCOUNT, "model": "model-1", **used},
        {"day": date(2026, 10, 1), "user_id": _ACCOUNT, "model": "model-1", **used},
    ]
    response = await admin.call(
        "GET", f"/{view['id']}/usage", params={"from": "2026-11-10", "to": "2026-11-12"}
    )
    assert response.json() == {
        "rows": [
            {
                "day": "2026-11-11",
                "account_id": _ACCOUNT,
                "email": "a@example.edu",
                "model": "model-1",
                **used,
            }
        ],
        "truncated": False,
    }


@pytest.mark.parametrize(
    "span",
    [
        {"from": "2026-11-12", "to": "2026-11-01"},
        {"from": "2026-01-01", "to": "2026-11-12"},
        # The calendar has no default week before it.
        {"to": "0001-01-03"},
    ],
)
async def test_a_usage_range_is_bounded(admin, span) -> None:
    view = await _created(admin)
    assert (await admin.call("GET", f"/{view['id']}/usage", params=span)).status_code == 422
