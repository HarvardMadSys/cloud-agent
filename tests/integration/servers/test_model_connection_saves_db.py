"""What a save of a model connection does to the database and to the turns that run on it.

Both sides through their own routes, over the real store: the connections of owners and the ones
the deployment provides. Only the provider is absent (``RecordedProvider``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_ending_residencies import _Host, _job, _member, host as host
from tests.integration.servers.test_pending_message_queue import (
    _OWNER,
    Api,
    _claim_body,
    api as api,
)
from tests.support.recorded_provider import RecordedProvider

from cloud_agent.api import admin_operator_models, model_connections as api_connections
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.application.models.model_connections import (
    connection_residency_credential,
    model_connection_cipher,
    operator_connection_cipher,
)
from cloud_agent.storage._sql.residency_ends import CONNECTION_CHANGED
from cloud_agent_shared.model_connections import MODEL_RELAY_CAPABILITY

if TYPE_CHECKING:
    from httpx import Response

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

OWNED = "/v1/agent/model-connections"
PROVIDED = "/admin/agent/operator-model-connections"
URL, NEW_URL = "https://models.example/v1", "https://moved.example/v1"
KEY, NEW_KEY, OTHER_KEY = (f"sk-{name}-key-0123456789" for name in ("first", "second", "third"))
_ADMIN = "connection-saves-admin-token"


@pytest.fixture
def provider(api: Api, monkeypatch: pytest.MonkeyPatch) -> RecordedProvider:
    """The provider both sides' routes ask, with those routes on the app."""
    monkeypatch.setenv("ADMIN_TOKEN", _ADMIN)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "connection-saves-settings-key-0123456789")
    api.app.include_router(api_connections.router)
    api.app.include_router(admin_operator_models.router)
    api.app.dependency_overrides[require_agent_owner] = lambda: {"user_id": _OWNER}
    return RecordedProvider().install(monkeypatch)


async def _call(api: Api, method: str, path: str, body: Any = None) -> Response:
    # The path says who asks: only the deployment's side takes the administrator's token.
    headers = {"Authorization": f"Bearer {_ADMIN}"} if path.startswith(PROVIDED) else {}
    return await api.client.request(method, path, json=body, headers=headers)


async def _saved(api: Api, side: str, *models: str) -> str:
    """The path of a new connection of ``side`` that turns may use."""
    body = {"name": "Mine", "base_url": URL, "api_key": KEY}
    if side == OWNED:
        body["models"] = list(models)
    created = await _call(api, "POST", side, body)
    assert created.status_code == 201, created.text
    path = f"{side}/{created.json()['id']}"
    if side == PROVIDED:
        assert (await _call(api, "PATCH", path, {"enabled": True})).status_code == 200
    return path


async def _key(api: Api, path: str) -> str:
    side, _, connection_id = path.rpartition("/")
    if side == OWNED:
        row = await api.store.model_connections.get_model_connection(
            user_id=_OWNER, connection_id=connection_id
        )
        return model_connection_cipher().decrypt(row["api_key_ciphertext"])
    row = await api.store.operator_models.get_operator_connection(connection_id=connection_id)
    return operator_connection_cipher().decrypt(row["api_key_ciphertext"])


async def test_no_database_connection_is_held_while_a_provider_is_asked(
    api: Api, provider: RecordedProvider
) -> None:
    in_use: list[int] = []

    async def note() -> None:
        in_use.append(api.pool.get_size() - api.pool.get_idle_size())

    provider.meanwhile = note
    owned = await _saved(api, OWNED, "model-1")
    provided = await _saved(api, PROVIDED)
    saved = {"base_url": URL, "connection_id": owned.rpartition("/")[2]}
    provider.listing = ["model-1", "model-2", "model-3"]
    for method, path, body in (
        ("POST", f"{OWNED}/discover-models", saved),
        ("PATCH", owned, {"api_key": NEW_KEY}),
        ("POST", f"{owned}/models", {"model": "model-2"}),
        ("POST", f"{owned}/recheck", {"model": "model-1"}),
        ("PATCH", provided, {"api_key": NEW_KEY}),
        ("POST", f"{provided}/refresh-models", None),
    ):
        asked = len(in_use)
        response = await _call(api, method, path, body)
        assert response.status_code == 200, response.text
        assert len(in_use) > asked, path
    assert set(in_use) == {0}


@pytest.mark.parametrize("side", [OWNED, PROVIDED])
async def test_a_save_that_another_overtook_during_its_check_writes_nothing(
    api: Api, provider: RecordedProvider, side: str
) -> None:
    path = await _saved(api, side, "model-1", "model-2")
    first: list[Response] = []

    async def another_key() -> None:
        if provider.journal[-1][0] == "check model":
            provider.meanwhile = None
            first.append(await _call(api, "PATCH", path, {"api_key": OTHER_KEY}))

    provider.meanwhile = another_key
    late = await _call(api, "PATCH", path, {"api_key": NEW_KEY, "name": "Late"})

    assert [response.status_code for response in first] == [200]
    kind = "model_connection_changed" if side == OWNED else "operator_model_connection_changed"
    assert (late.status_code, late.json()["detail"]["error"]["type"]) == (409, kind)
    assert await _key(api, path) == OTHER_KEY
    listed = (await _call(api, "GET", side)).json()
    rows = listed["connections"] if isinstance(listed, dict) else listed
    assert "Late" not in [row["name"] for row in rows]


@pytest.mark.parametrize("side", [OWNED, PROVIDED])
async def test_a_save_of_a_connection_deleted_during_its_check_finds_it_gone(
    api: Api, provider: RecordedProvider, side: str
) -> None:
    path = await _saved(api, side, "model-1")

    async def deleted() -> None:
        if provider.journal[-1][0] == "check model":
            provider.meanwhile = None
            assert (await _call(api, "DELETE", path)).status_code == 204

    provider.meanwhile = deleted
    late = await _call(api, "PATCH", path, {"api_key": NEW_KEY})

    kind = "model_connection_not_found" if side == OWNED else "operator_model_connection_not_found"
    assert (late.status_code, late.json()["detail"]["error"]["type"]) == (404, kind)
    table = "agent_model_connections" if side == OWNED else "agent_operator_model_connections"
    [row] = await api.pool.fetch(f"SELECT * FROM {table} WHERE id = $1", path.rpartition("/")[2])
    assert row["deleted_at"] is not None and row["api_key_ciphertext"] is None


async def _running(api: Api, path: str) -> dict[str, Any]:
    """A turn that runs on the connection at ``path``, its process bound to it."""
    job = await api.create(model="model-1", model_connection_id=path.rpartition("/")[2])
    body = _claim_body("w")
    body["attestation"]["runner_capabilities"].append(MODEL_RELAY_CAPABILITY)
    response = await api.client.post("/v1/agent/worker/claim", json=body)
    assert response.status_code == 200, response.text
    claim = response.json()
    assert claim["job_id"] == job["id"]
    claim["lease_generation"] = await api.pool.fetchval(
        "SELECT lease_generation FROM agent_attempts WHERE id = $1", claim["attempt_id"]
    )

    async def claimed(_job_id: str) -> dict[str, Any]:
        return dict(claim)

    api.claim = claimed  # type: ignore[method-assign]
    turn = await api.start(job)
    row = await api.pool.fetchrow("SELECT * FROM agent_jobs WHERE id = $1", job["id"])
    access = await connection_residency_credential(
        api.store,
        dict(row),
        row={"thread_id": turn["thread_id"], "generation": turn["residency_generation"]},
    )
    return {**turn, "claim_text": response.text, "access": access}


_NEW_URL = {"api_key": KEY, "base_url": NEW_URL}


@pytest.mark.parametrize(
    ("side", "method", "body", "ends"),
    [
        (OWNED, "PATCH", {"name": "New"}, False),
        (OWNED, "PATCH", {"models": ["model-1", "model-3"]}, False),
        (OWNED, "PATCH", {"api_key": NEW_KEY}, True),
        (OWNED, "PATCH", _NEW_URL, True),
        (OWNED, "PATCH", {"enabled": False}, True),
        (OWNED, "DELETE", None, True),
        (OWNED, "recheck", {"model": "model-1"}, False),
        (PROVIDED, "PATCH", {"name": "New"}, False),
        # The process holds no key of the deployment, so a new one ends nothing.
        (PROVIDED, "PATCH", {"api_key": NEW_KEY}, False),
        (PROVIDED, "PATCH", _NEW_URL, True),
        (PROVIDED, "PATCH", {"enabled": False}, True),
        (PROVIDED, "DELETE", None, True),
        (PROVIDED, "refresh-models", None, False),
    ],
)
async def test_which_change_ends_the_turns_on_a_connection(
    api: Api,
    host: _Host,
    provider: RecordedProvider,
    side: str,
    method: str,
    body: Any,
    ends: bool,
) -> None:
    path = await _saved(api, side, "model-1", "model-2")
    turn = await _running(api, path)

    changed = (
        await _call(api, method, path, body)
        if method.isupper()
        else await _call(api, "POST", f"{path}/{method}", body)
    )

    assert changed.status_code in (200, 204), changed.text
    assert host.closed == []
    assert host.interrupted == ([f"attempt:{turn['attempt_id']}"] if ends else [])
    assert (await _job(api, turn))[:2] == ("running", ends)
    await api.finish(turn, "cancelled" if ends else "succeeded")
    member = await _member(api, turn)
    if ends:
        assert host.closed == [(turn["thread_id"], turn["residency_generation"])]
        assert member["residency_status"] == "none"
        assert (await _job(api, turn))[2] == CONNECTION_CHANGED
    else:
        assert host.closed == []
        assert member["residency_status"] != "none"


async def test_a_turn_on_a_provided_connection_never_carries_its_key(
    api: Api,
    host: _Host,
    provider: RecordedProvider,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    path = await _saved(api, PROVIDED)
    turn = await _running(api, path)

    access = turn["access"]
    assert access.relayed is True
    claimed = turn["model_connection"]
    assert (claimed["connection_id"], claimed["relayed"]) == (path.rpartition("/")[2], True)
    assert not claimed.get("api_key")
    assert access.api_key and access.api_key != KEY
    # It is replaced while the turn runs, once by a save that is refused.
    assert (await _call(api, "PATCH", path, {"api_key": NEW_KEY})).status_code == 200
    provider.listing = 401
    assert (await _call(api, "PATCH", path, {"api_key": OTHER_KEY})).status_code == 422
    await api.finish(turn)

    stored = await _everything(api)
    logged = "".join(f"{record.getMessage()} {vars(record)}" for record in caplog.records)
    for key in (KEY, NEW_KEY, OTHER_KEY):
        assert key not in turn["claim_text"]
        assert key not in repr(access)
        assert key not in stored
        assert key not in logged
    assert await _key(api, path) == NEW_KEY


async def _everything(api: Api) -> str:
    """Every row of every table, as text."""
    tables = await api.pool.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    assert len(tables) > 20
    rows: list[str] = []
    for table in tables:
        name = table["tablename"]
        found = await api.pool.fetch(f'SELECT to_jsonb(t)::text AS row FROM "{name}" t')
        rows.extend(row["row"] for row in found)
    return "\n".join(rows)
