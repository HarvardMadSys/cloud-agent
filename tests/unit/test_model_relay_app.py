"""The model relay listener: nothing but the relay and a health check, with its own client."""

from __future__ import annotations

import contextlib
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from httpx import ASGITransport, AsyncClient
from tests.support.held_upstream import HeldUpstream
from tests.support.services import started_kind, use_services

from cloud_agent import app as app_module
from cloud_agent.bootstrap.lifespan import POOL_CLOSE_S
from cloud_agent.outbound.addresses import (
    EgressPolicy,
    check_addresses,
)
from cloud_agent.relays.model import relay as model_relay
from cloud_agent.relays.model.charges import CANCEL_WAIT_S, CUT_REQUESTS_S, LAST_TRY_S
from cloud_agent.relays.model.limits import ModelLimits, ReadLane
from cloud_agent.tokens import mint_residency_model_token

pytestmark = pytest.mark.asyncio

_COMPOSE = Path(__file__).resolve().parents[2] / "deploy/control-plane/docker-compose.yml"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "model-relay-app-test-secret")


async def test_the_listener_owns_no_background_work_and_forwards_with_its_own_client(monkeypatch):
    seen: list[dict] = []

    @contextlib.asynccontextmanager
    async def recording(app, **kwargs):
        seen.append(kwargs)
        use_services(app, started_kind(**kwargs))
        yield

    monkeypatch.setattr(app_module, "lifespan", recording)
    relay = app_module.create_model_relay_app()
    async with relay.router.lifespan_context(relay):
        client = relay.state.services.upstream
        # Pinned dials, no proxy from the environment, no redirects followed.
        assert client.follow_redirects is False and client.trust_env is False
        assert not client.is_closed
    assert client.is_closed
    assert seen == [{"background": False}]


async def test_the_listener_ends_the_process_large_bodies_are_decoded_in(monkeypatch):
    closed: list[bool] = []

    class _Lane(ReadLane):
        def close(self) -> None:
            closed.append(True)

    @contextlib.asynccontextmanager
    async def nothing(app, **kwargs):
        use_services(app, started_kind(**kwargs))
        yield

    monkeypatch.setattr(app_module, "lifespan", nothing)
    monkeypatch.setattr(model_relay, "_LIMITS", ModelLimits(lane=_Lane()))
    relay = app_module.create_model_relay_app()
    async with relay.router.lifespan_context(relay):
        assert closed == []
    assert closed == [True]


async def test_the_relay_holds_every_running_turn_s_answer_open_at_once():
    """A streamed answer holds its connection, and this one client carries every turn's."""
    check_addresses("provider.test", ["127.0.0.1"], EgressPolicy(allow_private=True))
    async with HeldUpstream() as provider, model_relay.relay_client() as client:
        url = f"http://provider.test:{provider.port}/v1/chat/completions"
        assert await provider.hold(client, url, 150) == {"served": 150}
        # Of the 150 whose answers ended it keeps twenty. Keeping all of them
        # made the next 150 calls take seconds to dispatch on the event loop
        # (``_UPSTREAM_LIMITS``), which is how CI found it.
        assert await provider.open_connections(at_most=20) == 20


async def test_a_request_reuses_its_connection_beside_many_held_answers():
    """More answers streaming than idle connections kept: each request dialled again."""
    check_addresses("provider.test", ["127.0.0.1"], EgressPolicy(allow_private=True))
    async with HeldUpstream() as provider, model_relay.relay_client() as client:
        url = f"http://provider.test:{provider.port}/v1/chat/completions"
        assert await provider.dialled_while_holding(client, url, held=25, calls=10) == 1


async def test_the_listener_contains_only_the_relay(monkeypatch):
    @contextlib.asynccontextmanager
    async def nothing(app, **kwargs):
        use_services(app, started_kind(**kwargs))
        yield

    monkeypatch.setattr(app_module, "lifespan", nothing)
    relay = app_module.create_model_relay_app()

    async with (
        relay.router.lifespan_context(relay),
        AsyncClient(transport=ASGITransport(app=relay), base_url="http://relay") as client,
    ):
        assert (await client.get("/healthz")).json() == {"status": "ok"}
        # Every other path is the relay's, and without a placeholder it answers nothing.
        for path in ("/docs", "/openapi.json", "/v1/agent/jobs", "/admin/agent/hosts", "/mcp"):
            response = await client.get(path)
            assert response.status_code == 401, path
            assert response.json()["error"]["code"] == "invalid_credential"


@pytest.mark.parametrize("factory", ["create_app", "create_mcp_app", "create_github_relay_app"])
async def test_no_other_listener_serves_the_model_relay(factory, monkeypatch):
    """A placeholder carried out of a sandbox buys nothing at the public edge or another relay."""

    @contextlib.asynccontextmanager
    async def nothing(app, **kwargs):
        use_services(app, started_kind(**kwargs))
        yield

    monkeypatch.setattr(app_module, "lifespan", nothing)
    other = getattr(app_module, factory)()
    placeholder = mint_residency_model_token(thread_id="athr_1", residency_generation=1)
    async with (
        other.router.lifespan_context(other),
        AsyncClient(transport=ASGITransport(app=other), base_url="http://other") as client,
    ):
        response = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {placeholder}"},
            json={"model": "m", "messages": []},
        )
    # Not the relay's answer in any form: no such route, or another relay's refusal.
    assert response.status_code in (401, 404, 405, 421)
    assert "invalid_credential" not in response.text and "provided_unavailable" not in response.text


async def test_docker_gives_a_stopping_listener_the_time_its_shutdown_may_take():
    """Without a graceful timeout uvicorn waits for open answers until Docker kills it."""
    service: dict[str, Any] = yaml.safe_load(_COMPOSE.read_text())["services"]["model-relay"]
    command = service["command"]
    open_requests = int(command[command.index("--timeout-graceful-shutdown") + 1])
    grace = re.fullmatch(r"(\d+)m", service["stop_grace_period"])
    assert grace is not None
    recording = 2 * CUT_REQUESTS_S + LAST_TRY_S + 3 * CANCEL_WAIT_S
    # Ten seconds are left for the rest of the teardown.
    assert int(grace[1]) * 60 >= open_requests + recording + POOL_CLOSE_S + 10
