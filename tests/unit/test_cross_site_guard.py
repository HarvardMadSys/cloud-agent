"""Cookie-authenticated writes from another site are refused before any route.

``SameSite=Lax`` keeps the session cookie off a cross-*site* POST, not off a
same-*site* one, and the web app shares its site with the gateway. What a
browser says about where a request came from (``Sec-Fetch-Site``, ``Origin``)
decides; a request with no session cookie, or with no browser behind it, is
left alone so hosts, workers and scripts are unaffected.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent import settings
from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE, LOCAL_SESSION_COOKIE_INSECURE
from cloud_agent.api._cross_site import CrossSiteWriteGuard
from cloud_agent.app import create_app, create_mcp_app

pytestmark = pytest.mark.asyncio

_WEB = "https://agents.example.org/agents"


@pytest.fixture(autouse=True)
def _deployment(monkeypatch):
    settings.reset_settings()
    monkeypatch.setenv("AGENT_WEB_BASE_URL", _WEB)
    monkeypatch.delenv("AGENT_PGADMIN_PUBLIC_URL", raising=False)
    yield
    settings.reset_settings()


@pytest.fixture()
async def client():
    app = FastAPI()
    app.add_middleware(CrossSiteWriteGuard)

    @app.post("/admin/agent/pgadmin/{path:path}")
    @app.api_route("/write", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    async def write() -> dict[str, bool]:
        return {"ok": True}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://agents.example.org"
    ) as async_client:
        yield async_client


def _session(name: str = LOCAL_SESSION_COOKIE) -> dict[str, str]:
    return {"Cookie": f"{name}=the-session"}


@pytest.mark.parametrize(
    ("method", "site"),
    [
        ("POST", "cross-site"),
        ("POST", "same-site"),
        ("PUT", "cross-site"),
        ("PATCH", "cross-site"),
        ("DELETE", "cross-site"),
    ],
)
async def test_a_write_from_another_site_with_the_session_is_refused(client, method, site):
    response = await client.request(
        method, "/write", headers={**_session(), "Sec-Fetch-Site": site}
    )
    assert response.status_code == 403
    assert response.json()["detail"]["error"]["type"] == "cross_site_request"
    assert response.headers["cache-control"] == "no-store"


async def test_the_pre_rename_cookie_name_is_guarded_too(client):
    response = await client.post(
        "/write",
        headers={**_session(LOCAL_SESSION_COOKIE_INSECURE), "Sec-Fetch-Site": "same-site"},
    )
    assert response.status_code == 403


@pytest.mark.parametrize("site", ["same-origin", "none"])
async def test_a_write_from_this_origin_passes(client, site):
    response = await client.post("/write", headers={**_session(), "Sec-Fetch-Site": site})
    assert response.status_code == 200


async def test_the_configured_web_origin_passes_from_a_sibling_host(client):
    """A deployment whose web app and API are separate hosts of one site."""
    response = await client.post(
        "/write",
        headers={
            **_session(),
            "Sec-Fetch-Site": "same-site",
            "Origin": "https://agents.example.org",
        },
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/admin/agent/pgadmin/sqleditor/query_tool/start/1", 200),
        ("/write", 403),
        ("/admin/agent/pgadmin-status", 403),
    ],
)
async def test_the_pgadmin_public_origin_writes_only_to_pgadmin(client, monkeypatch, path, status):
    monkeypatch.setenv(
        "AGENT_PGADMIN_PUBLIC_URL", "https://db.example.org:8443/api/admin/agent/pgadmin"
    )
    response = await client.post(
        path,
        headers={
            **_session(),
            "Sec-Fetch-Site": "same-site",
            "Origin": "https://db.example.org:8443",
        },
    )
    assert response.status_code == status


@pytest.mark.parametrize(
    ("secure", "origin", "status"),
    [
        (None, "https://agents.example.org", 200),
        (None, "https://evil.example.org", 403),
        (None, "https://agents.example.org.evil.example", 403),
        (None, "null", 403),
        (None, "http://agents.example.org", 403),
        (None, "https://agents.example.org:443", 200),
        (None, "https://agents.example.org:8443", 403),
        ("false", "http://agents.example.org", 200),
        ("false", "https://agents.example.org", 200),
    ],
)
async def test_without_fetch_metadata_the_origin_decides(
    client, monkeypatch, secure, origin, status
):
    """The request's own host passes; its scheme and port count.

    An older browser treats http and https of one host as one site.
    """
    monkeypatch.setenv("AGENT_WEB_BASE_URL", "https://web.example.org")
    if secure is None:
        monkeypatch.delenv("AGENT_SESSION_COOKIE_SECURE", raising=False)
    else:
        monkeypatch.setenv("AGENT_SESSION_COOKIE_SECURE", secure)
    response = await client.post("/write", headers={**_session(), "Origin": origin})
    assert response.status_code == status


async def test_a_request_with_no_browser_behind_it_passes(client):
    """Neither header: a script, a test client or a CLI holding the cookie."""
    assert (await client.post("/write", headers=_session())).status_code == 200


async def test_a_bearer_caller_is_never_checked(client):
    """Hosts and workers send no cookie; nothing ambient to abuse."""
    response = await client.post(
        "/write",
        headers={"Authorization": "Bearer aht.host.credential", "Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 200


@pytest.mark.parametrize("method", ["GET", "OPTIONS"])
async def test_safe_methods_pass(client, method):
    response = await client.request(
        method, "/write", headers={**_session(), "Sec-Fetch-Site": "cross-site"}
    )
    assert response.status_code == 200


async def test_the_main_listener_installs_the_guard_and_the_relay_does_not():
    assert any(entry.cls is CrossSiteWriteGuard for entry in create_app().user_middleware)
    assert not any(entry.cls is CrossSiteWriteGuard for entry in create_mcp_app().user_middleware)


async def test_the_main_listener_refuses_a_cross_site_sign_out():
    """End to end on a real route that needs no database for a cookie naming no session."""
    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="https://agents.example.org"
    ) as main:
        refused = await main.post(
            "/v1/session/logout", headers={**_session(), "Sec-Fetch-Site": "same-site"}
        )
        accepted = await main.post(
            "/v1/session/logout", headers={**_session(), "Sec-Fetch-Site": "same-origin"}
        )
    assert refused.status_code == 403
    assert "set-cookie" not in refused.headers
    assert accepted.status_code == 200


# ── GETs that change state ────────────────────────────────────────────────

#: Each GET route that starts a chat's stopped container, or records an
#: environment action's outcome, as one concrete request of it.
_STATE_CHANGING = [
    "/v1/agent/jobs/ajob_1/files",
    "/v1/agent/jobs/ajob_1/files/restore",
    "/v1/agent/jobs/ajob_1/files/image",
    "/v1/agent/jobs/ajob_1/files/download",
    "/v1/agent/jobs/ajob_1/workspace/archive",
    "/v1/agent/jobs/ajob_1/artifacts/images",
    "/v1/agent/jobs/ajob_1/terminals",
    "/v1/agent/jobs/ajob_1/terminals/term_1/stream",
    "/v1/agent/jobs/ajob_1/git",
    "/v1/agent/jobs/ajob_1/git/metadata",
    "/v1/agent/jobs/ajob_1/git/file",
    "/v1/agent/environment-action-runs/arun_1",
]

#: What each of those routes calls that changes state.
_STARTS_OR_RECORDS = (
    "_sandbox_manager_for_job",
    "_whole_workspace_sandbox_manager",
    "_workspace_sandbox_manager",
    "_terminal_owner_workspace",
    "_agent_job_git_workspace",
    "fence_workspace_start",
    "_action_context",
)


@pytest.fixture()
async def guarded():
    app = FastAPI()
    app.add_middleware(CrossSiteWriteGuard)

    @app.get("/{path:path}")
    async def read(path: str) -> dict[str, str]:
        return {"path": path}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://agents.example.org"
    ) as async_client:
        yield async_client


@pytest.mark.parametrize("path", _STATE_CHANGING)
async def test_a_get_that_starts_a_container_is_checked_as_a_write(guarded, path):
    """Otherwise a page elsewhere that knew a job id could keep a victim's container up."""
    refused = await guarded.get(path, headers={**_session(), "Sec-Fetch-Site": "same-site"})
    same_origin = await guarded.get(path, headers={**_session(), "Sec-Fetch-Site": "same-origin"})
    no_session = await guarded.get(path, headers={"Sec-Fetch-Site": "same-site"})

    assert refused.status_code == 403
    assert refused.json()["detail"]["error"]["type"] == "cross_site_request"
    assert (same_origin.status_code, no_session.status_code) == (200, 200)


@pytest.mark.parametrize(
    "path",
    [
        "/v1/agent/jobs/ajob_1",
        "/v1/agent/jobs/ajob_1/trajectory/stream",
        "/v1/agent/environment-runs/a",
    ],
)
async def test_a_get_that_only_reads_still_passes_from_anywhere(guarded, path):
    response = await guarded.get(path, headers={**_session(), "Sec-Fetch-Site": "cross-site"})

    assert response.status_code == 200


async def test_every_get_route_that_starts_a_container_is_checked():
    """A GET route added later that starts the container is guarded, or this fails."""
    import inspect
    import re

    from tests.servers.test_admin_surface_guards import _flatten

    from cloud_agent.api._cross_site import STATE_CHANGING_GETS

    found = set()
    for route in _flatten(create_app().routes):
        if "GET" not in route.methods:
            continue
        source = inspect.getsource(route.endpoint)
        if any(re.search(rf"\b{name}\(", source) for name in _STARTS_OR_RECORDS):
            concrete = re.sub(r"\{[^}]+\}", "x", route.path)
            assert STATE_CHANGING_GETS.fullmatch(concrete), route.path
            found.add(route.path)
    assert len(found) == len(_STATE_CHANGING)
