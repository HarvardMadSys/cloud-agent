"""The sandbox-facing listener exposes the relay and nothing else."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent.app import create_app, create_mcp_app

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

#: The relay's own prefix, and the liveness path a tunnel health check needs.
_MCP_PREFIX = "/v1/agent/mcp"
_ALWAYS = {"/healthz"}


def _paths(app) -> set[str]:
    return set(app.openapi().get("paths", {}))


@pytest.fixture(scope="module")
def mcp_paths() -> set[str]:
    return _paths(create_mcp_app())


@pytest.fixture(scope="module")
def control_plane() -> Any:
    """The main listener, shared: its schema is slow to build; docs are gated per request."""
    return create_app()


@pytest.fixture(scope="module")
def control_plane_paths(control_plane: Any) -> set[str]:
    return _paths(control_plane)


def test_every_route_is_the_relay_or_liveness(mcp_paths: set[str]) -> None:
    """The relay is mounted and nothing else is, whatever else the service grows."""
    relay = sorted(path for path in mcp_paths if path.startswith(_MCP_PREFIX))
    assert relay, "the listener serves no relay routes at all"
    strays = sorted(
        path for path in mcp_paths if not path.startswith(_MCP_PREFIX) and path not in _ALWAYS
    )
    assert not strays, (
        "the sandbox-facing listener exposes routes outside the MCP relay: "
        f"{strays}. A sandbox reaches this port directly."
    )


def test_the_control_planes_own_routes_are_absent(
    mcp_paths: set[str], control_plane_paths: set[str]
) -> None:
    """Derived from the real route table, so a new router cannot slip past."""
    trusted = {
        path
        for path in control_plane_paths
        if not path.startswith(_MCP_PREFIX) and path not in _ALWAYS
    }
    assert trusted, "sanity: the control plane should have routes of its own"
    assert "/healthz" in control_plane_paths, "built for contract tests though not published"
    leaked = sorted(trusted & mcp_paths)
    assert not leaked, f"reachable from a sandbox: {leaked}"


def test_the_control_plane_serves_no_tool_route(control_plane_paths: set[str]) -> None:
    """The relay lives on the MCP listener alone, never behind the public edge."""
    assert _MCP_PREFIX not in control_plane_paths


@pytest.mark.parametrize("method", ["POST"])
@pytest.mark.parametrize("path", [_MCP_PREFIX, _MCP_PREFIX + "/docs"])
def test_a_tool_call_on_the_control_plane_finds_no_route(
    control_plane: Any, method: str, path: str
) -> None:
    """Asked over HTTP, not read from the schema."""
    from fastapi.testclient import TestClient

    response = TestClient(control_plane).request(
        method, path, json={} if method == "POST" else None
    )
    assert response.status_code == 404, (method, path, response.status_code)


def test_the_owner_facing_mcp_surface_stays_on_the_control_plane(
    control_plane_paths: set[str],
) -> None:
    """Moving the relay must not take connections, OAuth or approvals with it."""
    from fastapi import FastAPI

    from cloud_agent.api import mcp_connections

    management = FastAPI()
    management.include_router(mcp_connections.router)
    expected = _paths(management)
    assert expected, "sanity: the management router should have routes of its own"
    missing = sorted(expected - control_plane_paths)
    assert not missing, f"the control plane lost owner-facing MCP routes: {missing}"


def test_connection_management_is_not_reachable_from_a_sandbox(mcp_paths: set[str]) -> None:
    """Adding a connection or approving a call is owner work, not sandbox work."""
    prefix = _MCP_PREFIX + "/"
    management = sorted(path for path in mcp_paths if path.startswith(prefix))
    assert not management, f"the sandbox listener serves management routes: {management}"


def test_the_sandbox_tunnel_lands_on_the_relay_listener() -> None:
    """The separation only holds if the tunnel actually points at it."""
    import re
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[2]
    host_stack = yaml.safe_load(
        (root / "deploy" / "host" / "docker-compose.sandbox.yml").read_text()
    )
    tunnel = host_stack["services"]["mcp-tunnel"]["environment"]["TUNNEL_REMOTE_PORT"]
    default = re.search(r":-(\d+)", str(tunnel))
    assert default, f"the MCP tunnel's remote port has no default: {tunnel!r}"

    control_plane = yaml.safe_load(
        (root / "deploy" / "control-plane" / "docker-compose.yml").read_text()
    )
    served = control_plane["services"]["mcp-relay"]["command"]
    assert default.group(1) in served, (
        f"the sandbox's tunnel forwards to port {default.group(1)}, which is not "
        f"the port the MCP-only listener serves ({served})"
    )


def test_the_relay_listener_runs_no_background_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reaper and the publisher belong to exactly one process."""
    from contextlib import asynccontextmanager

    from fastapi.testclient import TestClient

    entered: list[dict[str, Any]] = []

    @asynccontextmanager
    async def lifespan(app: Any, **kwargs: Any) -> AsyncIterator[None]:
        entered.append(kwargs)
        yield

    monkeypatch.setattr("cloud_agent.app.lifespan", lifespan)
    with TestClient(create_mcp_app()):
        pass

    assert entered == [{"background": False}], (
        "the relay listener shares the control plane's lifespan and would "
        "start a second reaper and publisher against the same database"
    )


_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")


@pytest.mark.parametrize("path", _DOCS_PATHS)
@pytest.mark.parametrize("enabled", ["true"])
def test_the_mcp_listener_never_publishes_api_docs(monkeypatch, path: str, enabled) -> None:
    """A sandbox's listener describes nothing, even where a developer turned docs on."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("AGENT_API_DOCS", enabled)
    assert TestClient(create_mcp_app()).get(path).status_code == 404


@pytest.mark.parametrize("path", _DOCS_PATHS)
def test_the_main_listener_publishes_no_api_docs_by_default(
    monkeypatch, control_plane: Any, path: str
) -> None:
    """The schema and the CDN-loaded pages are a developer's opt-in, not the default."""
    from fastapi.testclient import TestClient

    monkeypatch.delenv("AGENT_API_DOCS", raising=False)
    assert TestClient(control_plane).get(path).status_code == 404


def test_the_main_listener_publishes_api_docs_when_asked(monkeypatch, control_plane: Any) -> None:
    from fastapi.testclient import TestClient

    monkeypatch.setenv("AGENT_API_DOCS", "true")
    client = TestClient(control_plane)
    assert "/healthz" in client.get("/openapi.json").json()["paths"]
    assert client.get("/docs").status_code == 200
