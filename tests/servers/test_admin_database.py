"""The pgAdmin proxy authorizes every request and isolates credentials."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.api import admin_database
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.app import install_admin_no_store

ADMIN = {"Authorization": "Bearer test-database-admin"}
ROOT = "/v1/admin/pgadmin"
PUBLIC = f"https://agents.example.org/agents/api{ROOT}"


@pytest.fixture
async def database_api(monkeypatch):
    settings.reset_settings()
    monkeypatch.setenv("ADMIN_TOKEN", "test-database-admin")
    monkeypatch.setenv("AGENT_PGADMIN_URL", "http://pgadmin:5050")
    monkeypatch.setenv("AGENT_WEB_BASE_URL", "https://agents.example.org/agents/")
    monkeypatch.delenv("AGENT_PGADMIN_PUBLIC_URL", raising=False)
    monkeypatch.delenv("AGENT_PGADMIN_BOOTSTRAP_DIR", raising=False)
    monkeypatch.delenv("AGENT_PGADMIN_BOOTSTRAP_URL", raising=False)
    monkeypatch.delenv("AGENT_PGADMIN_BOOTSTRAP_PUBLIC_URL", raising=False)
    app = FastAPI()
    audit = AsyncMock()
    use_services(app, storage=SimpleNamespace(audit=audit))
    app.include_router(admin_database.router)
    install_admin_no_store(app)
    seen = []
    clients = []
    result = {"status": 200, "headers": [], "content": b"PING", "error": None}

    async def answer(request: httpx.Request):
        await request.aread()
        seen.append(request)
        if result["error"]:
            raise result["error"]
        return httpx.Response(
            result["status"],
            headers=result["headers"],
            stream=result.get("stream") or httpx.ByteStream(result["content"]),
        )

    def upstream_client():
        client = AsyncClient(transport=httpx.MockTransport(answer))
        clients.append(client)
        return client

    monkeypatch.setattr(admin_database, "pgadmin_client", upstream_client)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        yield client, seen, result, audit, clients, app
    settings.reset_settings()


async def test_every_entry_point_requires_admin_before_contacting_pgadmin(database_api):
    client, seen, _, _, _, _ = database_api
    for path in ("/database-tools", "/pgadmin/static/app.js"):
        response = await client.get(f"/v1/admin{path}")
        assert response.status_code == 401, path
        assert response.headers["cache-control"] == "no-store", path
    assert seen == []


async def test_the_status_checks_health_and_returns_only_the_public_url(database_api):
    client, seen, _, _, clients, _ = database_api
    response = await client.get("/v1/admin/database-tools", headers=ADMIN)
    assert response.json() == {
        "enabled": True,
        "available": True,
        "url": f"{PUBLIC}/",
        "setup_required": False,
        "restore_url": None,
    }
    assert seen[0].url == "http://pgadmin:5050/misc/ping"
    assert "authorization" not in seen[0].headers
    assert response.headers["cache-control"] == "no-store"
    assert clients[0].is_closed


async def test_an_unconfigured_service_has_no_launch_link(database_api, monkeypatch):
    client, seen, _, _, _, _ = database_api
    monkeypatch.delenv("AGENT_PGADMIN_URL")
    response = await client.get("/v1/admin/database-tools", headers=ADMIN)
    assert response.json() == {
        "enabled": False,
        "available": False,
        "url": None,
        "setup_required": False,
        "restore_url": None,
    }
    assert (await client.get(f"{ROOT}/", headers=ADMIN)).status_code == 503
    assert seen == []


async def test_an_unavailable_service_has_no_launch_link_and_no_private_error_details(database_api):
    client, _, result, _, clients, _ = database_api
    result["error"] = httpx.ConnectError("private service diagnostics")
    status = await client.get("/v1/admin/database-tools", headers=ADMIN)
    assert status.json() == {
        "enabled": True,
        "available": False,
        "url": None,
        "setup_required": False,
        "restore_url": None,
    }
    proxy = await client.get(f"{ROOT}/", headers=ADMIN)
    assert proxy.status_code == 503
    assert "private service diagnostics" not in proxy.text
    assert all(client.is_closed for client in clients)


async def test_proxy_streams_form_body_query_and_csrf_without_agent_credentials(database_api):
    client, seen, result, _, clients, _ = database_api
    result["headers"] = [("content-type", "application/json")]
    result["content"] = b'{"success": 1}'
    response = await client.post(
        f"{ROOT}/query_tool/run?sid=7&query=a%2Bb",
        headers={
            **ADMIN,
            "Cookie": (
                "cloud_agent_session=agent-secret; __Host-cloud_agent_session=agent-secret; "
                "pga4_session=pgadmin-session; other=secret"
            ),
            "X-pgA-CSRFToken": "csrf-proof",
            "X-Forwarded-User": "spoofed-admin",
            "X-Script-Name": "/spoofed",
            "Origin": "https://agents.example.org",
            "Content-Type": "application/json",
        },
        content=b'{"sql":"select 1"}',
    )
    assert response.json() == {"success": 1}
    request = seen[0]
    assert request.url == "http://pgadmin:5050/query_tool/run?sid=7&query=a%2Bb"
    assert request.content == b'{"sql":"select 1"}'
    assert request.headers["x-pga-csrftoken"] == "csrf-proof"
    assert request.headers["cookie"] == "pga4_session=pgadmin-session"
    assert request.headers["host"] == "agents.example.org"
    assert request.headers["x-script-name"] == f"/agents/api{ROOT}"
    assert request.headers["x-scheme"] == "https"
    assert "authorization" not in request.headers
    assert "x-forwarded-user" not in request.headers
    assert response.headers["cache-control"] == "no-store"
    assert clients[0].is_closed


async def test_cookie_scope_and_redirect_keep_the_public_proxy_prefix(database_api):
    client, _, result, audit, _, _ = database_api
    result["status"] = 302
    result["headers"] = [
        ("location", "http://pgadmin:5050/login?next=%2Fbrowser"),
        ("set-cookie", "pga4_session=session; Path=/; Domain=pgadmin"),
        ("set-cookie", "remember_token=remembered; Path=/"),
        ("set-cookie", "cloud_agent_session=never-accept-this; Path=/"),
        ("cache-control", "public, max-age=3600"),
    ]
    response = await client.get(f"{ROOT}/", headers=ADMIN)
    assert response.headers["location"] == f"/agents/api{ROOT}/login?next=%2Fbrowser"
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 2
    for cookie in cookies:
        assert f"Path=/agents/api{ROOT}/" in cookie
        assert "Domain=" not in cookie
        assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie
    assert "cloud_agent_session" not in " ".join(cookies)
    assert response.headers["cache-control"] == "no-store"
    audit.record_admin_action.assert_awaited_once()
    assert audit.record_admin_action.call_args.kwargs["actor_id"] == "admin-token"


#: The pgAdmin path where the web app's origin serves the API under ``/api``.
API_ROOT = f"/api{ROOT}"


async def redirected(database_api, monkeypatch, location: str) -> str:
    """Where the browser is sent when pgAdmin answers its ``/browser/`` page with ``location``."""
    client, _, result, _, _, _ = database_api
    monkeypatch.setenv("AGENT_WEB_BASE_URL", "https://agents.example.org")
    result["status"] = 302
    result["headers"] = [("location", location)]
    response = await client.get(f"{ROOT}/browser/", headers=ADMIN)
    return response.headers["location"]


async def test_a_redirect_cannot_take_pgadmin_off_its_path(database_api, monkeypatch):
    """After a redirect CSP checks the host but not the path, so the proxy keeps the path."""
    locations = [
        # A dot segment after the prefix, which the browser resolves.
        f"{API_ROOT}/../settings",
        # A relative address, which the browser resolves against the page.
        "../../x",
        # An escaped dot segment, which the browser resolves too.
        f"{API_ROOT}/%2e%2e/x",
        # Escaped backslashes, which a proxy in front may decode.
        f"{API_ROOT}/..%5C..%5Csettings",
        # Backslashes, which the browser reads as slashes.
        "\\..\\..\\settings",
        f"https://agents.example.org\\@other.example{API_ROOT}/../settings",
        # This origin, spelled another way.
        f"//user@agents.example.org{API_ROOT}/../settings",
        f"http://2130706433{API_ROOT}/../settings",
    ]
    sent = {at: await redirected(database_api, monkeypatch, at) for at in locations}
    assert sent == dict.fromkeys(locations, f"{API_ROOT}/")


async def test_a_redirect_within_pgadmin_or_to_another_host_keeps_its_target(
    database_api, monkeypatch
):
    elsewhere = "https://login.example.com/authorize?state=1"
    expected = {
        # pgAdmin's own address from its root gains the prefix, and keeps its query.
        "/browser/?next=%2F..%2F": f"{API_ROOT}/browser/?next=%2F..%2F",
        "http://pgadmin:5050/login?next=%2Fbrowser": f"{API_ROOT}/login?next=%2Fbrowser",
        # A relative address resolves against the page the browser asked for.
        "../misc/ping": f"{API_ROOT}/misc/ping",
        # Another host's address passes unchanged; CSP refuses it by its host.
        elsewhere: elsewhere,
    }
    sent = {at: await redirected(database_api, monkeypatch, at) for at in expected}
    assert sent == expected


#: The proxy's framing policy, which every proxied page carries as well.
FRAMING_POLICY = "frame-ancestors 'self'; object-src 'none'; base-uri 'self'"
PGADMIN_ONLY = (
    f"connect-src {PUBLIC}/ wss://agents.example.org/agents/api{ROOT}/ blob: data:; "
    f"form-action {PUBLIC}/; frame-src {PUBLIC}/ blob: data:; worker-src {PUBLIC}/ blob:"
)


@pytest.mark.parametrize("status", [200, 500])
async def test_pgadmin_pages_cannot_reach_the_rest_of_the_shared_origin(database_api, status):
    """pgAdmin shares the Agent origin and its session; its pages stay on its path."""
    client, _, result, _, _, _ = database_api
    own = "default-src 'self' ws: http: data: blob:; script-src 'self' 'nonce-abc'"
    result["status"] = status
    result["headers"] = [
        ("content-type", "text/html"),
        ("content-security-policy", own),
        ("cross-origin-opener-policy", "unsafe-none"),
        ("x-frame-options", "ALLOWALL"),
        ("x-content-type-options", "sniff-away"),
    ]
    response = await client.get(f"{ROOT}/browser/", headers=ADMIN)
    assert response.status_code == status
    # Every policy is enforced; pgAdmin's own is not replaced.
    assert response.headers.get_list("content-security-policy") == [
        own,
        FRAMING_POLICY,
        PGADMIN_ONLY,
    ]
    assert response.headers.get_list("cross-origin-opener-policy") == ["same-origin"]
    assert response.headers.get_list("x-frame-options") == ["SAMEORIGIN"]
    assert response.headers.get_list("x-content-type-options") == ["nosniff"]


async def test_the_isolation_policy_follows_the_public_proxy_url(database_api, monkeypatch):
    client, _, _, _, _, _ = database_api
    monkeypatch.setenv("AGENT_PGADMIN_PUBLIC_URL", "http://localhost:3003/a;b,c/api" + ROOT)
    response = await client.get(f"{ROOT}/", headers=ADMIN)
    page = f"http://localhost:3003/a%3Bb%2Cc/api{ROOT}/"
    assert response.headers.get_list("content-security-policy")[-1] == (
        f"connect-src {page} ws://localhost:3003/a%3Bb%2Cc/api{ROOT}/ blob: data:; "
        f"form-action {page}; frame-src {page} blob: data:; worker-src {page} blob:"
    )
    monkeypatch.setenv("AGENT_PGADMIN_PUBLIC_URL", "http://[::1]:3003/api" + ROOT)
    response = await client.get(f"{ROOT}/", headers=ADMIN)
    assert response.headers.get_list("content-security-policy")[-1] == (
        "connect-src 'self' blob: data:; form-action 'self'; "
        "frame-src 'self' blob: data:; worker-src 'self' blob:"
    )


@pytest.mark.parametrize(
    ("path", "error", "status"),
    [
        # A control character cannot be sent upstream at all.
        (f"{ROOT}/%7F", None, 404),
        (f"{ROOT}/browser/", httpx.ConnectError("private diagnostics"), 503),
    ],
)
async def test_the_proxys_own_answers_are_sandboxed(database_api, path, error, status):
    """A pgAdmin page may frame these; sandboxed, they lend it no same-origin window."""
    client, seen, result, _, _, _ = database_api
    result["error"] = error
    response = await client.get(path, headers=ADMIN)
    assert response.status_code == status
    assert response.headers["content-security-policy"] == "sandbox"
    assert response.headers["cache-control"] == "no-store"
    assert "private diagnostics" not in response.text
    # Only the unreachable service was ever asked.
    assert len(seen) == (1 if status == 503 else 0)


async def test_a_dot_segment_is_refused_before_pgadmin_is_asked(database_api):
    """A browser resolves dot segments before sending, and the edges refuse escaped ones."""
    client, seen, _, _, _, _ = database_api
    answers = {}
    for path in ("..%2Fsettings", "%2e%2E/x", "browser%5C..%5Cx", "browser/.%2Fx"):
        response = await client.get(f"{ROOT}/{path}", headers=ADMIN)
        policy = response.headers.get("content-security-policy")
        answers[path] = (response.status_code, policy)
    assert answers == dict.fromkeys(answers, (404, "sandbox"))
    assert seen == []


async def test_dots_within_a_name_are_no_dot_segment(database_api):
    client, seen, _, _, _, _ = database_api
    response = await client.get(f"{ROOT}/static/..x/.y/z../app.min.js", headers=ADMIN)
    assert response.status_code == 200
    assert seen[0].url.path == "/static/..x/.y/z../app.min.js"


@pytest.mark.parametrize("configuration", ["unset", "not named"])
async def test_refusals_for_the_configuration_are_sandboxed_too(
    database_api, monkeypatch, configuration
):
    client, seen, _, _, _, _ = database_api
    if configuration == "unset":
        monkeypatch.delenv("AGENT_PGADMIN_URL")
    elif configuration == "malformed":
        monkeypatch.setenv("AGENT_PGADMIN_URL", "http://pgadmin/bad")
    else:
        save_pgadmin_url("http://169.254.169.254")
    response = await client.get(f"{ROOT}/browser/", headers=ADMIN)
    assert response.status_code == 503
    assert response.headers["content-security-policy"] == "sandbox"
    assert response.headers["cache-control"] == "no-store"
    assert seen == []


async def test_pgadmin_sessions_are_separate_for_each_request(database_api):
    client, seen, result, _, clients, _ = database_api
    result["headers"] = [("set-cookie", "pga4_session=admin-a; Path=/")]
    await client.get(f"{ROOT}/browser", headers=ADMIN)
    await client.get(f"{ROOT}/browser", headers={**ADMIN, "Cookie": "pga4_session=admin-b"})
    assert "cookie" not in seen[0].headers
    assert seen[1].headers["cookie"] == "pga4_session=admin-b"
    assert clients[0] is not clients[1]
    assert all(client.is_closed for client in clients)


async def test_permission_is_checked_again_after_the_launch(database_api):
    client, seen, _, _, _, app = database_api
    await client.get(f"{ROOT}/", headers=ADMIN)

    async def revoked():
        raise HTTPException(status_code=403, detail="Admin permission revoked")

    app.dependency_overrides[verify_admin_access] = revoked
    response = await client.post(f"{ROOT}/query_tool/run", headers=ADMIN, content=b"select 1")
    assert response.status_code == 403
    assert len(seen) == 1


@pytest.mark.parametrize(
    "upstream",
    ["https://user:password@private.example", "file:///tmp/pgadmin"],
)
async def test_bad_configuration_is_refused_without_echoing_secrets(
    database_api, monkeypatch, upstream
):
    client, seen, _, _, _, _ = database_api
    monkeypatch.setenv("AGENT_PGADMIN_URL", upstream)
    response = await client.get("/v1/admin/database-tools", headers=ADMIN)
    assert response.status_code == 503
    assert upstream not in response.text
    assert seen == []


async def test_bare_path_and_root_variant_and_custom_api_prefix(database_api, monkeypatch):
    client, _, _, _, _, _ = database_api
    monkeypatch.setenv("AGENT_WEB_BASE_URL", "http://localhost:3003")
    response = await client.get(ROOT, headers=ADMIN)
    assert response.headers["location"] == f"http://localhost:3003/api{ROOT}/"
    monkeypatch.setenv("AGENT_PGADMIN_PUBLIC_URL", f"https://api.example.org/control{ROOT}/")
    response = await client.get(ROOT, headers=ADMIN)
    assert response.headers["location"] == f"https://api.example.org/control{ROOT}/"


async def test_a_public_url_saved_before_the_paths_were_shorter_still_works(
    database_api, monkeypatch
):
    client, _, _, _, _, _ = database_api
    former = "/".join(["https://agents.example.org/api/admin", "agent", "pgadmin"])
    monkeypatch.setenv("AGENT_PGADMIN_PUBLIC_URL", former)
    response = await client.get(ROOT, headers=ADMIN)
    assert response.headers["location"] == f"https://agents.example.org/api{ROOT}/"


async def test_path_cannot_change_the_private_upstream_host(database_api):
    client, seen, _, _, _, _ = database_api
    await client.get(f"{ROOT}//other.example/path", headers=ADMIN)
    assert seen[0].url.host == "pgadmin"


def save_pgadmin_url(url: str) -> None:
    """Save the URL the way Admin Settings does, after its own validation."""
    settings.apply_settings(
        1,
        settings.encode_changes(
            {"pgadmin_url": url, "web_base_url": "https://agents.example.org/agents"}
        ),
    )


@pytest.mark.parametrize(
    "saved",
    [
        "http://169.254.169.254",
        "http://pgadmin:5051",
        "https://pgadmin:5050",
    ],
)
async def test_a_saved_url_the_deployment_does_not_name_is_never_contacted(database_api, saved):
    """Admin Settings choose the pgAdmin service; they cannot aim the proxy elsewhere."""
    client, seen, _, audit, _, _ = database_api
    save_pgadmin_url(saved)
    for path in (
        "/v1/admin/database-tools",
        ROOT,
        f"{ROOT}/",
        f"{ROOT}/latest/meta-data/iam/security-credentials/",
    ):
        response = await client.get(path, headers=ADMIN)
        assert response.status_code == 503, path
        assert saved not in response.text
    response = await client.put(f"{ROOT}/latest/api/token", headers=ADMIN, content=b"token")
    assert response.status_code == 503
    assert seen == []
    audit.record_admin_action.assert_not_awaited()


@pytest.mark.parametrize(
    ("environment", "saved"),
    [
        # The bundled service, saved in Admin Settings as #413 documented.
        ({}, "HTTP://PGADMIN:5050/"),
        (
            {"AGENT_PGADMIN_URL": "http://database-tools.internal:8080"},
            "http://database-tools.internal:8080",
        ),
        (
            {"AGENT_PGADMIN_BOOTSTRAP_URL": "https://pgadmin.internal/"},
            "https://pgadmin.internal:443",
        ),
    ],
)
async def test_a_saved_url_may_name_any_pgadmin_service_the_deployment_names(
    database_api, monkeypatch, environment, saved
):
    client, seen, _, _, _, _ = database_api
    monkeypatch.delenv("AGENT_PGADMIN_URL")
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    save_pgadmin_url(saved)
    status = await client.get("/v1/admin/database-tools", headers=ADMIN)
    assert status.json()["available"] is True
    response = await client.get(f"{ROOT}/browser/", headers=ADMIN)
    assert response.status_code == 200
    assert {request.url.host for request in seen} == {httpx.URL(saved).host}


SETUP = "/v1/admin/database-tools/setup"
CREDENTIALS = {"email": "first-admin@example.org", "password": "test-initial-password-42"}


@pytest.fixture
def setup_volume(database_api, monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_URL", "http://pgadmin:5050")
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_PUBLIC_URL", PUBLIC)
    database_api[2]["error"] = httpx.ConnectError("pgAdmin is waiting for setup")
    return tmp_path


async def test_setup_requires_current_admin_and_same_origin(database_api, setup_volume):
    client, seen, _, _, _, app = database_api
    assert (await client.post(SETUP, json=CREDENTIALS)).status_code == 401
    response = await client.post(
        SETUP, headers={**ADMIN, "Origin": "https://other.example.org"}, json=CREDENTIALS
    )
    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert seen == []
    assert list(setup_volume.iterdir()) == []

    async def revoked():
        raise HTTPException(status_code=403, detail="Admin permission revoked")

    app.dependency_overrides[verify_admin_access] = revoked
    assert (await client.post(SETUP, headers=ADMIN, json=CREDENTIALS)).status_code == 403
    assert list(setup_volume.iterdir()) == []


async def test_first_setup_is_private_once_only_and_audited(database_api, setup_volume):
    client, _, _, audit, _, _ = database_api
    assert (await client.get("/v1/admin/database-tools", headers=ADMIN)).json()["setup_required"]
    response = await client.post(
        SETUP, headers={**ADMIN, "Origin": "https://agents.example.org"}, json=CREDENTIALS
    )
    assert response.status_code == 202
    assert response.json() == {
        "enabled": True,
        "available": False,
        "url": None,
        "setup_required": False,
        "restore_url": None,
    }
    assert response.headers["cache-control"] == "no-store"
    for name, value in CREDENTIALS.items():
        path = setup_volume / name
        assert path.read_text() == value
        assert path.stat().st_mode & 0o777 == 0o640
        assert value not in response.text
    audit.record_admin_action.assert_awaited_once()
    assert audit.record_admin_action.call_args.kwargs["actor_id"] == "admin-token"
    assert CREDENTIALS["password"] not in str(audit.record_admin_action.call_args)
    assert not (await client.get("/v1/admin/database-tools", headers=ADMIN)).json()[
        "setup_required"
    ]

    repeat = await client.post(
        SETUP, headers=ADMIN, json={**CREDENTIALS, "password": "another-password-42"}
    )
    assert repeat.status_code == 409
    assert (setup_volume / "password").read_text() == CREDENTIALS["password"]


async def test_setup_says_that_its_settings_are_saved_when_they_cannot_be_loaded(
    database_api, setup_volume, monkeypatch
):
    settings.apply_settings(1, {"pgadmin_url": "", "pgadmin_public_url": ""})
    repository = SimpleNamespace(update_settings=AsyncMock(return_value=(2, {})))
    database_api[5].state.services.storage.settings = repository

    def unreadable(revision, encoded):
        raise settings.SettingsEncryptionError("unreadable")

    monkeypatch.setattr(settings, "apply_settings", unreadable)
    install_domain_errors(database_api[5])
    response = await database_api[0].post(SETUP, headers=ADMIN, json=CREDENTIALS)
    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "settings_saved_not_loaded"
    assert list(setup_volume.iterdir()) == []


async def test_setup_cannot_replace_a_running_pgadmin_account(database_api, setup_volume):
    client, _, result, _, _, _ = database_api
    result["error"] = None
    assert (await client.post(SETUP, headers=ADMIN, json=CREDENTIALS)).status_code == 409
    assert list(setup_volume.iterdir()) == []


@pytest.mark.parametrize("configured", [False, True])
async def test_missing_setup_storage_is_sanitized(database_api, monkeypatch, tmp_path, configured):
    client, _, result, _, _, _ = database_api
    result["error"] = httpx.ConnectError("private diagnostics")
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_URL", "http://pgadmin:5050")
    if configured:
        monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_DIR", str(tmp_path / "missing"))
    response = await client.post(SETUP, headers=ADMIN, json=CREDENTIALS)
    assert response.status_code == 503
    assert str(tmp_path) not in response.text
    assert CREDENTIALS["password"] not in response.text
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "body",
    [
        {**CREDENTIALS, "password": "invalid-secret\npassword"},
        {**CREDENTIALS, "email": "unsafe'address@example.org"},
        [CREDENTIALS],
    ],
)
async def test_setup_validation_never_echoes_credentials(database_api, setup_volume, body):
    client, seen, _, _, _, _ = database_api
    response = await client.post(SETUP, headers=ADMIN, json=body)
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert "secret" not in response.text and CREDENTIALS["password"] not in response.text
    assert all(set(error) == {"loc", "msg", "type"} for error in response.json()["detail"])
    assert list(setup_volume.iterdir()) == []
    assert seen == []


async def test_first_setup_enables_saved_settings_but_later_resets_remain_authoritative(
    database_api, setup_volume
):
    client, _, result, audit, _, app = database_api
    initial = {
        "pgadmin_url": "",
        "pgadmin_public_url": "",
        "web_base_url": "https://agents.example.org/agents",
    }
    settings.apply_settings(1, initial)
    repository = SimpleNamespace(update_settings=AsyncMock())
    repository.update_settings.return_value = (
        2,
        {**initial, "pgadmin_url": "http://pgadmin:5050", "pgadmin_public_url": PUBLIC},
    )
    app.state.services.storage.settings = repository

    # A deployment can enable first setup after an existing settings row imported a blank URL.
    status = await client.get("/v1/admin/database-tools", headers=ADMIN)
    assert status.json()["setup_required"] is True
    assert (await client.post(SETUP, headers=ADMIN, json=CREDENTIALS)).status_code == 202
    repository.update_settings.assert_awaited_once_with(
        {"pgadmin_url": "http://pgadmin:5050", "pgadmin_public_url": PUBLIC},
        actor_id="admin-token",
        admin_ip="127.0.0.1",
    )
    assert CREDENTIALS["password"] not in str(audit.record_admin_action.call_args_list)
    result["error"] = None
    assert (await client.get("/v1/admin/database-tools", headers=ADMIN)).json()[
        "url"
    ] == f"{PUBLIC}/"

    # Resetting the runtime URL must not resurrect it from legacy environment values.
    settings.apply_settings(3, initial)
    disabled = await client.get("/v1/admin/database-tools", headers=ADMIN)
    # #1720: setup is done, so the page names the setting to restore, not "never enabled".
    assert disabled.json() == {
        "enabled": False,
        "available": False,
        "url": None,
        "setup_required": False,
        "restore_url": "http://pgadmin:5050",
    }
    assert (await client.get(f"{ROOT}/", headers=ADMIN)).status_code == 503
    assert (await client.post(SETUP, headers=ADMIN, json=CREDENTIALS)).status_code == 409
    assert repository.update_settings.await_count == 1


async def test_first_setup_does_not_replace_a_different_saved_pgadmin_service(
    database_api, setup_volume, monkeypatch
):
    client, _, _, _, _, _ = database_api
    # The deployment names the other service; only then may settings select it.
    monkeypatch.setenv("AGENT_PGADMIN_URL", "http://other-private-pgadmin:5050")
    settings.apply_settings(
        1,
        {
            "pgadmin_url": "http://other-private-pgadmin:5050",
            "pgadmin_public_url": PUBLIC,
        },
    )
    status = await client.get("/v1/admin/database-tools", headers=ADMIN)
    assert status.json()["setup_required"] is False
    assert (await client.post(SETUP, headers=ADMIN, json=CREDENTIALS)).status_code == 409
    assert list(setup_volume.iterdir()) == []


def setup_actions(audit: AsyncMock) -> list[tuple[str, bool]]:
    return [
        (call.kwargs["action"], call.kwargs["success"])
        for call in audit.record_admin_action.call_args_list
    ]


async def test_a_failed_first_setup_can_be_retried(database_api, monkeypatch, tmp_path):
    """The operator's case: a slash on the bootstrap URL and a volume not yet writable."""
    client, _, result, audit, _, app = database_api
    monkeypatch.delenv("AGENT_PGADMIN_URL")
    volume = tmp_path / "pgadmin-bootstrap"
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_DIR", str(volume))
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_URL", "http://pgadmin:5050/")
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_PUBLIC_URL", PUBLIC)
    result["error"] = httpx.ConnectError("pgAdmin is waiting for setup")
    initial = {
        "pgadmin_url": "",
        "pgadmin_public_url": "",
        "web_base_url": "https://agents.example.org/agents",
    }
    settings.apply_settings(1, initial)
    saved = {**initial, "pgadmin_url": "http://pgadmin:5050", "pgadmin_public_url": PUBLIC}
    repository = SimpleNamespace(update_settings=AsyncMock(return_value=(2, saved)))
    app.state.services.storage.settings = repository

    failed = await client.post(SETUP, headers=ADMIN, json=CREDENTIALS)
    assert failed.status_code == 503
    # The connection is saved and recorded first, without the slash, and the failure is on record.
    repository.update_settings.assert_awaited_once_with(
        {"pgadmin_url": "http://pgadmin:5050", "pgadmin_public_url": PUBLIC},
        actor_id="admin-token",
        admin_ip="127.0.0.1",
    )
    assert setup_actions(audit) == [("agent.database.pgadmin.setup", False)]
    # Saved without the slash, the connection is still the bootstrap service.
    status = await client.get("/v1/admin/database-tools", headers=ADMIN)
    assert status.json()["setup_required"] is True

    volume.mkdir()
    retried = await client.post(SETUP, headers=ADMIN, json=CREDENTIALS)
    assert retried.status_code == 202
    assert (volume / "email").read_text() == CREDENTIALS["email"]
    assert repository.update_settings.await_count == 1
    assert setup_actions(audit)[1:] == [("agent.database.pgadmin.setup", True)]


async def test_the_first_request_of_a_pgadmin_session_is_audited_wherever_it_lands(
    database_api,
):
    """The launch link opens the root, but a browser can enter at any URL."""
    client, _, _, audit, _, _ = database_api
    session = {**ADMIN, "Cookie": "pga4_session=pgadmin-session"}

    await client.get(f"{ROOT}/browser/", headers=ADMIN)
    await client.post(f"{ROOT}/login", headers=ADMIN, content=b"email=a")
    await client.get(f"{ROOT}/browser/", headers=session)
    await client.get(f"{ROOT}/", headers=session)

    calls = [call.kwargs for call in audit.record_admin_action.await_args_list]
    assert [call["action"] for call in calls] == ["agent.database.pgadmin.open"] * 3
    assert [call["details"] for call in calls] == [
        {"pgadmin_session": "new"},
        {"pgadmin_session": "new"},
        {"pgadmin_session": "existing"},
    ]
    assert all(call["actor_id"] == "admin-token" for call in calls)


class _BreaksOff(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"PI"
        raise httpx.RemoteProtocolError("the answer broke off")


@pytest.mark.parametrize("fails", ["the body", "the audit"])
async def test_a_request_that_fails_leaves_no_connection_to_pgadmin_open(
    database_api, monkeypatch, fails
):
    client, _, result, _, clients, _ = database_api

    async def unavailable(*_args, **_kwargs):
        raise RuntimeError("no audit")

    if fails == "the body":
        result["stream"] = _BreaksOff()
        expected = httpx.RemoteProtocolError
    else:
        monkeypatch.setattr(admin_database, "log_admin_action", unavailable)
        expected = RuntimeError
    with pytest.raises(expected):
        await client.get(f"{ROOT}/", headers=ADMIN)
    assert clients[0].is_closed
