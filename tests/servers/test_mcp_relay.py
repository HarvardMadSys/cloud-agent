"""Who may call the MCP relay at all.

Every request is authorized against the attempt fence before the relay reads
anything else: the credential must be a chat's residency MCP credential, and
the attempt its residency is serving must still be live. These are the
refusals at the one endpoint every runtime is given.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.storage import OneFake

from cloud_agent.api import mcp_relay as agent_mcp_router
from cloud_agent.api.deps import get_storage
from cloud_agent.tokens import SCOPE_FULL, mint_residency_mcp_token, mint_worker_token
from cloud_agent_shared.shared_protocol import RESIDENCY_MCP_CREDENTIAL_PREFIX

pytestmark = pytest.mark.asyncio

_FENCE = {"job_id": "ajob_abc", "attempt_id": 5, "lease_generation": 2}
_THREAD = "athr_abc"
_RESIDENCY = 4
_MCP = "/v1/agent/mcp"


@pytest.fixture(autouse=True)
def _secrets(monkeypatch):
    """Provide the signing secret credentials are minted under."""
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "mcp-relay-secret-value-32-bytes-x")


class FakeJobStore:
    """A fence that is live or not, for a job with no connections bound."""

    def __init__(self) -> None:
        self.live = True
        #: The attempt the chat's residency is serving, as the store reads it.
        self.residency_turn = dict(_FENCE)

    async def resolve_residency_attempt(
        self, *, thread_id: str, residency_generation: int
    ) -> dict[str, Any] | None:
        if (thread_id, residency_generation) != (_THREAD, _RESIDENCY):
            return None
        return dict(self.residency_turn)

    async def resolve_model_credential(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        residency_generation: int | None = None,
    ) -> dict[str, Any] | None:
        if not self.live or (job_id, attempt_id, lease_generation) != tuple(_FENCE.values()):
            return None
        if residency_generation != _RESIDENCY:
            return None
        return {
            "user_id": "owner-1",
            "job_id": job_id,
            "thread_id": _THREAD,
            "mcp_bindings": [],
            "model": "glm-5.1",
        }


@pytest.fixture()
def store() -> FakeJobStore:
    """A store resolving the test fence."""
    return FakeJobStore()


@pytest.fixture()
async def client(store):
    """A relay client over the fake store."""
    app = FastAPI()
    app.include_router(agent_mcp_router.router)
    app.dependency_overrides[get_storage] = lambda: OneFake(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
        yield api


def _auth() -> dict[str, str]:
    """Authorization header for the chat's residency MCP credential."""
    credential = mint_residency_mcp_token(thread_id=_THREAD, residency_generation=_RESIDENCY)
    return {"Authorization": f"Bearer {credential}"}


def _signed_worker_token(scope: str) -> str:
    """A correctly signed worker token of ``scope``, whether or not anything mints one now."""
    import hashlib
    import hmac
    import json

    from cloud_agent.tokens import _TOKEN_PREFIX, _b64encode, _signing_key

    payload = json.dumps(
        {
            "j": _FENCE["job_id"],
            "a": _FENCE["attempt_id"],
            "g": _FENCE["lease_generation"],
            "s": scope,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    signature = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    return f"{_TOKEN_PREFIX}.{_b64encode(payload)}.{_b64encode(signature)}"


def _rpc(method: str) -> dict[str, Any]:
    """One JSON-RPC request body."""
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}


async def test_a_dead_fence_stops_reaching_tools(store, client):
    """Cancelling a job revokes its tools exactly as it revokes inference.

    The credential the relay answered while the attempt was live is refused
    once its fence dies.
    """
    live = await client.post(_MCP, json=_rpc("tools/list"), headers=_auth())
    assert live.status_code == 200
    assert "result" in live.json()
    store.live = False
    response = await client.post(_MCP, json=_rpc("initialize"), headers=_auth())
    assert response.status_code == 401


async def test_a_stale_lease_generation_stops_buying_tools(store, client):
    """The fence is read fresh on every call, so revocation is automatic.

    The moment the reaper supersedes the attempt or the owner cancels, the same
    credential stops working -- there is no key to remember to revoke, which is
    the whole reason this service holds the fence rather than the gateway. Here
    the residency still names the attempt under a lease that is no longer live.
    """
    store.residency_turn = {**_FENCE, "lease_generation": 1}
    response = await client.post(_MCP, json=_rpc("tools/list"), headers=_auth())
    assert response.status_code == 401


async def test_an_ordinary_api_key_is_not_a_job_token(client):
    """This endpoint is for sandboxes; a user key is refused outright."""
    response = await client.post(
        _MCP, json=_rpc("initialize"), headers={"Authorization": "Bearer hyi-not-an-agent-token"}
    )
    assert response.status_code == 401


async def test_mcp_still_requires_its_own_token(client):
    """Always available still requires an authenticated, live attempt."""
    response = await client.post(_MCP, json=_rpc("tools/list"))
    assert response.status_code == 401


@pytest.mark.parametrize("scope", [SCOPE_FULL, "mcp", "model"])
async def test_no_worker_token_reaches_the_relay(client, scope):
    """Only the residency's credential opens the relay, whatever the scope of a worker token.

    The runner's own ``full`` token is refused: reporting events and driving
    terminal transitions is not a reason to be able to call somebody's tools.
    So is a correctly signed per-attempt ``mcp`` token, which claims carried
    until no host read it (#974) and which this relay accepted until then. The
    relay reads neither any more, so each is a 401, where a ``full`` token used
    to get a 403 ``insufficient_scope`` from the scope check that went with it.
    The pre-grant ``model`` scope no longer parses at all (#822): an escaped
    pre-cutover credential cannot even name itself here. Each token is signed
    correctly, so the refusal is the scope check rather than a signature failure.
    """
    token = mint_worker_token(**_FENCE) if scope == SCOPE_FULL else _signed_worker_token(scope)
    response = await client.post(
        _MCP, json=_rpc("tools/list"), headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 401
    # `{"detail": {"error": ...}}`, not `{"error": ...}`: this service installs
    # no handler that unwraps FastAPI's envelope, unlike the gateway.
    assert response.json()["detail"]["error"]["type"] == "invalid_request_error"


async def test_a_gateway_inference_grant_is_not_accepted_here(client):
    """An ``agr`` grant authorizes models at the gateway and nothing here.

    This service cannot verify one -- it holds none of the gateway's signing
    material -- so the refusal is structural rather than a policy. Asserted
    anyway: "it happens not to parse" and "we refuse it" fail differently when
    somebody later adds a gateway client to this module.
    """
    response = await client.post(
        _MCP, json=_rpc("tools/list"), headers={"Authorization": "Bearer agr.cGF5bG9hZA.c2ln"}
    )
    assert response.status_code in (401, 403)


@pytest.mark.parametrize("made_up", [False, True])
async def test_without_the_signing_key_a_tool_call_is_refused_for_now(
    client, store, monkeypatch, caplog, made_up
):
    """A 503, not a 401: an MCP client answers a 401 by trying to sign in."""
    forged = {"Authorization": f"Bearer {RESIDENCY_MCP_CREDENTIAL_PREFIX}e30.e30"}
    headers = forged if made_up else _auth()
    monkeypatch.delenv("AGENT_CONTROL_TOKEN_SECRET")

    async def untouched(**_kwargs: Any) -> None:
        pytest.fail("the store was asked about an unverified credential")

    monkeypatch.setattr(store, "resolve_residency_attempt", untouched)
    response = await client.post(_MCP, json=_rpc("tools/list"), headers=headers)

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert response.json()["detail"]["error"]["type"] == "server_error"
    assert not [record for record in caplog.records if record.exc_info]
    assert headers["Authorization"].removeprefix("Bearer ") not in caplog.text
