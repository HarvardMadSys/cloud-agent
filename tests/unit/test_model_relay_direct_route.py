"""The operator's route to a provider inside the network: what is taken, and one real dial."""

from __future__ import annotations

import contextlib

import httpx
import pytest
from tests.support.held_upstream import AT_ONCE, HeldUpstream
from tests.support.services import started_kind, use_services

from cloud_agent import app as app_module
from cloud_agent.outbound.addresses import EndpointRejected, UncheckedTarget
from cloud_agent.relays.model import relay as model_relay
from cloud_agent.relays.model.direct_route import (
    ENV_DIRECT_ROUTE,
    DirectRoute,
    DirectRouteInvalid,
    configured_direct_route,
)


@pytest.mark.parametrize("value", [None, "", "  "])
def test_without_the_variable_there_is_no_route(monkeypatch, value) -> None:
    monkeypatch.delenv(ENV_DIRECT_ROUTE, raising=False)
    if value is not None:
        monkeypatch.setenv(ENV_DIRECT_ROUTE, value)
    assert configured_direct_route() is None


@pytest.mark.parametrize(
    ("value", "route"),
    [
        (
            "https://Models.example=http://gateway:3001",
            DirectRoute(provider=("models.example", 443), address="http://gateway:3001"),
        ),
        (
            "https://models.example:443/=http://10.0.0.7/",
            DirectRoute(provider=("models.example", 443), address="http://10.0.0.7"),
        ),
    ],
)
def test_a_route_is_two_origins(monkeypatch, value, route) -> None:
    monkeypatch.setenv(ENV_DIRECT_ROUTE, value)
    assert configured_direct_route() == route
    assert route.serves("https://models.example/v1")
    assert not route.serves("http://models.example/v1")


@pytest.mark.parametrize(
    "value",
    [
        "http://gateway:3001",
        "http://models.example=http://gateway:3001",
        "https://models.example=",
        "https://models.example=gateway:3001",
        "https://models.example=ftp://gateway",
        # Its certificate would have to name the inside address.
        "https://models.example=https://gateway:3001",
        "https://models.example/v1=http://gateway:3001",
        "https://models.example=http://gateway:3001/v1",
        "https://models.example=http://gateway:3001/?a=b",
        "https://models.example=http://user:hunter2@gateway:3001",
    ],
)
def test_the_relay_does_not_start_on_a_route_it_cannot_use(monkeypatch, value) -> None:
    monkeypatch.setenv(ENV_DIRECT_ROUTE, value)
    with pytest.raises(DirectRouteInvalid) as refused:
        app_module.create_model_relay_app()
    assert "hunter2" not in str(refused.value)


@pytest.mark.asyncio
async def test_the_listener_starts_with_the_route_of_its_environment(monkeypatch) -> None:
    @contextlib.asynccontextmanager
    async def nothing(app, **kwargs):
        use_services(app, started_kind(**kwargs))
        yield

    monkeypatch.setattr(app_module, "lifespan", nothing)
    monkeypatch.setenv(ENV_DIRECT_ROUTE, "https://models.example=http://gateway:3001")
    relay = app_module.create_model_relay_app()
    async with relay.router.lifespan_context(relay):
        assert relay.state.services.direct_route == DirectRoute(
            provider=("models.example", 443), address="http://gateway:3001"
        )


@pytest.mark.asyncio
async def test_the_relays_own_client_dials_the_address_inside_once_it_is_checked() -> None:
    async with HeldUpstream() as provider, model_relay.relay_client() as client:
        address = f"http://127.0.0.1:{provider.port}"
        with pytest.raises((UncheckedTarget, httpx.ConnectError)):
            await client.get(f"{address}/{AT_ONCE}")
        route = DirectRoute(provider=("models.example", 443), address=address)
        assert await route.origin() == httpx.URL(f"{address}/")
        assert (await client.get(f"{address}/{AT_ONCE}")).text == "ok"
        assert provider.connections == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "address",
    ["8.8.8.8", "[2001:4860:4860::8888]", "[::ffff:8.8.8.8]", "169.254.169.254", "10.1.2.3"],
)
async def test_only_a_private_address_outside_the_protected_ranges_is_dialled(
    monkeypatch, address
) -> None:
    monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", "10.0.0.0/8")
    route = DirectRoute(provider=("models.example", 443), address=f"http://{address}:3001")
    with pytest.raises(EndpointRejected):
        await route.origin()
    inside = DirectRoute(provider=("models.example", 443), address="http://172.20.0.2:3001")
    assert await inside.origin() == httpx.URL("http://172.20.0.2:3001/")
