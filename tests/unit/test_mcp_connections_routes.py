"""Every MCP owner route is behind the owner guard, except the provider's OAuth callback."""

from __future__ import annotations

from fastapi.routing import APIRoute

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.mcp_connections import router


def _dependencies(route: APIRoute) -> list[str]:
    return [dependency.call.__name__ for dependency in route.dependant.dependencies]


def test_only_the_oauth_callback_is_served_without_the_owner_guard() -> None:
    """The callback comes from the provider: it reads its browser's session itself."""
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    assert len(routes) == len(router.routes) > 1
    unguarded = {
        route.name: _dependencies(route)
        for route in routes
        if require_agent_owner not in [d.call for d in route.dependant.dependencies]
    }
    assert unguarded == {
        "oauth_callback": ["never_cached", "get_storage", "_callback_session_user"]
    }
