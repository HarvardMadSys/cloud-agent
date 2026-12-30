"""Every browser read/write requires a current, explicit account permission."""

from __future__ import annotations

import ast
import inspect
import textwrap
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Depends, FastAPI, Header, Request
from httpx import ASGITransport, AsyncClient
from tests.servers.test_admin_surface_guards import _flatten
from tests.support.owners import SESSIONS, CountedAccounts, use_session_secret
from tests.support.services import use_services

from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE
from cloud_agent.accounts.directory import LocalOwnerDirectory, OwnerDirectoryError
from cloud_agent.api import _owner_auth
from cloud_agent.api._owner_auth import (
    authenticate_agent_owner,
    owner_stream_guard,
    require_agent_owner,
)
from cloud_agent.api.deps import (
    get_owner_directory,
    get_storage,
    verify_admin_access,
)
from cloud_agent.api.hosts import authenticate_host
from cloud_agent.api.worker import _worker_claims
from cloud_agent.domain.agent_access import AgentAccess

pytestmark = pytest.mark.asyncio
_OWNER = "user_1"


class _Directory:
    def __init__(self, permissions: list[str] | None = None, *, outage: bool = False):
        self.permissions = permissions if permissions is not None else ["agent.use"]
        self.outage = outage
        self.asked: list[str] = []

    async def agent_access(self, user_id: str) -> AgentAccess:
        self.asked.append(user_id)
        if self.outage:
            raise OwnerDirectoryError("unavailable")
        return AgentAccess(allowed="agent.use" in self.permissions, permissions=self.permissions)


def _app(directory: _Directory, role: str = "admin") -> FastAPI:
    app = FastAPI()

    @app.get("/probe")
    @app.post("/probe")
    async def owner(user: dict[str, Any] = Depends(require_agent_owner)):
        return user

    @app.get("/admin/probe")
    @app.post("/admin/probe")
    async def admin(actor: str = Depends(verify_admin_access)):
        return {"actor": actor}

    app.dependency_overrides[authenticate_agent_owner] = lambda: {
        "user_id": _OWNER,
        "role": role,
        "authenticated": True,
    }
    app.dependency_overrides[get_owner_directory] = lambda: directory
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(local_accounts=SESSIONS)
    return app


@pytest.mark.parametrize("role", ["free", "admin"])
async def test_allowed_owners_work_independently_of_role(role):
    directory = _Directory()
    async with AsyncClient(
        transport=ASGITransport(app=_app(directory, role)), base_url="https://test"
    ) as client:
        response = await client.get("/probe")
    assert response.status_code == 200
    assert response.json()["agent_access"] == {"allowed": True, "permissions": ["agent.use"]}
    assert response.json()["role"] == role
    # No admin flag rides along with the owner identity: admin authority is
    # answered by verify_admin_access on the admin surface, never by a field
    # an owner route could branch on.
    assert "is_admin" not in response.json()
    assert directory.asked == [_OWNER]


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_an_old_admin_session_cannot_bypass_a_denial(method):
    directory = _Directory([])
    async with AsyncClient(
        transport=ASGITransport(app=_app(directory)), base_url="https://test"
    ) as client:
        response = await client.request(method, "/probe")
        assert response.status_code == 403
        assert directory.asked == [_OWNER]
        # Nor is the denial kept: a grant is used at once.
        directory.permissions = ["agent.use"]
        assert (await client.request(method, "/probe")).status_code == 200
    assert directory.asked == [_OWNER, _OWNER]


async def test_unavailable_policy_never_falls_back_to_session_role():
    directory = _Directory(outage=True)
    async with AsyncClient(
        transport=ASGITransport(app=_app(directory)), base_url="https://test"
    ) as client:
        first = await client.get("/probe")
        again = await client.get("/probe")
    assert (first.status_code, again.status_code) == (503, 503)
    # Nothing is kept: the directory is asked again and admits nothing.
    assert directory.asked == [_OWNER, _OWNER]


async def test_a_withdrawal_stops_the_very_next_request():
    """The directory reads the account row each time: no decision is kept."""
    directory = _Directory()
    async with AsyncClient(
        transport=ASGITransport(app=_app(directory)), base_url="https://test"
    ) as client:
        assert (await client.get("/probe")).status_code == 200
        directory.permissions = []
        assert (await client.get("/probe")).status_code == 403
        assert (await client.post("/probe")).status_code == 403
    assert directory.asked == [_OWNER, _OWNER, _OWNER]


async def test_the_admin_surface_asks_the_directory_on_every_request(admin_env):
    directory = _Directory(permissions=["agent.use", "agent.admin"])
    async with AsyncClient(
        transport=ASGITransport(app=_app(directory)), base_url="https://test"
    ) as client:
        client.cookies.set(LOCAL_SESSION_COOKIE, SESSIONS.sign_in(_OWNER))
        assert (await client.get("/probe")).status_code == 200
        assert (await client.get("/admin/probe")).status_code == 200
        directory.permissions = ["agent.use"]
        assert (await client.get("/admin/probe")).status_code == 403
    assert directory.asked == [_OWNER, _OWNER, _OWNER]


def _session_app(accounts: CountedAccounts) -> FastAPI:
    """The owner check over real sessions, and an owner stream's check beside it."""
    app = FastAPI()
    storage = SimpleNamespace(local_accounts=accounts)
    use_services(app, storage=storage, owners=LocalOwnerDirectory(accounts))

    @app.get("/probe")
    async def owner(user: dict[str, Any] = Depends(require_agent_owner)):
        return user

    @app.get("/stream/{change}")
    async def stream(
        change: str, request: Request, user: dict[str, Any] = Depends(require_agent_owner)
    ):
        still_admitted = owner_stream_guard(request, user["user_id"])
        before = await still_admitted()
        if change == "withdrawn":
            accounts.add(_OWNER, approved=False)
        elif change == "signed-out":
            accounts.revoke_all()
        return [before, await still_admitted()]

    return app


async def test_an_owner_request_reads_its_account_once(monkeypatch):
    """The session read brings the whole account, and the next request reads it anew."""
    use_session_secret(monkeypatch)
    accounts = CountedAccounts()
    async with AsyncClient(
        transport=ASGITransport(app=_session_app(accounts)), base_url="https://test"
    ) as client:
        client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in(_OWNER))
        admitted = await client.get("/probe")
        assert admitted.status_code == 200
        assert admitted.json()["agent_access"] == {"allowed": True, "permissions": ["agent.use"]}
        assert accounts.reads == ["browser_state"]

        accounts.add(_OWNER, approved=False)
        refused = await client.get("/probe")
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Agent access has not been granted for this account."
    assert accounts.reads == ["browser_state"] * 2


@pytest.mark.parametrize(
    ("change", "after"), [("none", True), ("withdrawn", False), ("signed-out", False)]
)
async def test_an_open_stream_ends_with_its_owners_access(monkeypatch, change, after):
    """The check between frames never answers from what the request was admitted on."""
    use_session_secret(monkeypatch)
    monkeypatch.setattr(_owner_auth, "LOCAL_STREAM_RECHECK_S", 0.0)
    accounts = CountedAccounts()
    async with AsyncClient(
        transport=ASGITransport(app=_session_app(accounts)), base_url="https://test"
    ) as client:
        client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in(_OWNER))
        response = await client.get(f"/stream/{change}")
    assert response.json() == [True, after]


def _gates(route: Any) -> list[Any]:
    """Every dependency callable reachable from a route, inherited ones included."""
    calls: list[Any] = []
    stack = list(getattr(route.dependant, "dependencies", []))
    while stack:
        dependant = stack.pop()
        call = getattr(dependant, "call", None)
        if call is not None:
            calls.append(call)
        stack.extend(getattr(dependant, "dependencies", None) or [])
    return calls


#: Gates that read the account again before they allow a request. Compared by
#: identity, so a dependency that merely shares the name does not count.
#: verify_admin_access is a browser gate too: its session path requires a fresh
#: agent.admin decision, even though ADMIN_TOKEN needs no user lookup.
REVALIDATING_GATES = (require_agent_owner, verify_admin_access)

#: What a machine-to-machine route authenticates with instead. These carry
#: their own capability credential and have no browser session behind them to
#: have gone stale, so revalidating a *user* on them would be checking the
#: wrong thing. Named by the call each route actually makes, not by URL prefix:
#: a prefix exempts whatever is put under it, which is the same "the next one
#: falls off the list" failure this test exists to catch.
MACHINE_GATES = (authenticate_host,)

#: Routes that answer without a session or a machine credential, on purpose.
#: Keyed by method and served path, so nothing inherits an exemption by sharing
#: a prefix, and each one says why it needs none.
PUBLIC_ROUTES = {
    ("GET", "/healthz"): "liveness only; it reads nothing about anyone",
    ("GET", "/readyz"): "says whether the service is ready, naming a check and nothing else",
    ("GET", "/v1/agent/site-config"): "the deployment's public appearance, read before sign-in",
    ("GET", "/v1/agent/site-config/photos/{digest}"): (
        "a photo of the public Team page, read before sign-in"
    ),
    ("POST", "/v1/session/logout"): "only ends the session it was sent with",
    ("GET", "/v1/session/me"): "asks the directory for a fresh decision in its handler",
    ("POST", "/v1/agent/host/register"): "redeems a one-time enrollment token",
    ("POST", "/v1/compute/node-registrations"): "redeems a node's one-time registration token",
    # The API description pages answer 404 unless an administrator turns the
    # api_docs setting on; they read the setting, never a caller.
    ("GET", "/openapi.json"): "the API schema, served only while api_docs is on",
    ("GET", "/docs"): "the API reference page, served only while api_docs is on",
    ("GET", "/docs/oauth2-redirect"): "the reference page's redirect, only while api_docs is on",
    ("GET", "/redoc"): "the API reference page, served only while api_docs is on",
    ("GET", "/v1/agent/mcp/oauth/callback/{provider}"): (
        "finishes only the OAuth flow the signed-in account started"
    ),
    # Accounts. Sign-in and recovery run before there is a session.
    ("GET", "/v1/auth/config"): "says which sign-in this deployment offers, before sign-in",
    ("POST", "/v1/auth/signup"): "creates an unverified account, so there is no session yet",
    ("POST", "/v1/auth/login"): "creates the session",
    ("POST", "/v1/auth/verify-email"): (
        "redeems a single-use emailed token, for the browser that signed the account up, "
        "a session of the account or the account's password"
    ),
    ("POST", "/v1/auth/verify-email/code"): (
        "redeems a verification link's emailed code, for the browser that signed the account "
        "up, a session of the account or the account's password"
    ),
    ("POST", "/v1/auth/resend-verification"): "mails a link; answers the same for any address",
    ("POST", "/v1/auth/forgot-password"): "mails a link; answers the same for any address",
    ("POST", "/v1/auth/reset-password"): "redeems a single-use emailed token",
    ("GET", "/v1/waitlist"): (
        "identity only by design: the server-side session row is read on every request"
    ),
    ("POST", "/v1/waitlist"): (
        "identity only by design: applying is what an unadmitted account may do"
    ),
    ("GET", "/v1/auth/options"): "says what the sign-in pages offer, before sign-in",
    ("POST", "/v1/auth/setup/admin"): "redeems the one-time first-run setup code",
    ("POST", "/v1/auth/phone/code"): "sends a code; answers the same for any number",
    ("POST", "/v1/auth/phone/signup"): "redeems a single-use code; there is no session yet",
    ("POST", "/v1/auth/phone/login"): "redeems a single-use code, creating the session",
    ("GET", "/v1/auth/accounts"): (
        "the browser's own chooser: reads its server-side browser row on every request"
    ),
    ("POST", "/v1/auth/switch"): (
        "re-reads the browser row and the chosen account's live session in its handler"
    ),
    ("DELETE", "/v1/auth/accounts/{account_id}"): "only signs an account out of its own browser",
    ("POST", "/v1/auth/logout-all"): "only ends the browser it was sent with",
    ("PUT", "/v1/auth/account/locale"): (
        "identity only, re-read per request: stores the account's own interface language"
    ),
    ("GET", "/v1/auth/account"): (
        "identity only by design: the server-side session row is read on every request"
    ),
    ("POST", "/v1/auth/account/password"): (
        "identity only, re-read per request, and the owner proves it again in the handler"
    ),
    ("POST", "/v1/auth/account/email"): (
        "identity only, re-read per request, and the owner proves it again in the handler"
    ),
    ("POST", "/v1/auth/account/phone"): (
        "identity only, re-read per request, and the owner proves it again in the handler"
    ),
    ("DELETE", "/v1/auth/account/phone"): (
        "identity only, re-read per request, and the owner proves it again in the handler"
    ),
    ("POST", "/v1/auth/account/delete"): (
        "identity only, re-read per request, and the owner proves it again in the handler"
    ),
    ("DELETE", "/v1/auth/account/provider"): (
        "identity only, re-read per request, and the owner proves it again in the handler"
    ),
    ("POST", "/v1/auth/provider/start"): (
        "starts a sign-in before there is a session; its state is bound to this browser"
    ),
    ("POST", "/v1/auth/provider/link"): (
        "identity only, re-read per request, and the owner proves it again in the handler"
    ),
    ("POST", "/v1/auth/provider/open"): (
        "identity only, re-read per request, and the owner proves it again in the handler"
    ),
    ("GET", "/v1/auth/provider/account"): "identity only, re-read per request",
    ("POST", "/v1/auth/provider/finish"): (
        "redeems a single-use state bound to the browser or the account that started it"
    ),
}


def _calls_worker_claims(endpoint: Any) -> bool:
    """Whether the handler itself verifies a worker token."""
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(endpoint)))
    except (OSError, TypeError):  # pragma: no cover - defensive
        return False
    calls = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_worker_claims"
        for node in ast.walk(tree)
    )
    return calls and getattr(endpoint, "__globals__", {}).get("_worker_claims") is _worker_claims


def _unguarded(routes: list[Any]) -> list[str]:
    """``METHOD path`` for each route no gate covers and no exemption names."""
    unguarded: list[str] = []
    for route in routes:
        calls = _gates(route)
        if any(call is gate for call in calls for gate in (*REVALIDATING_GATES, *MACHINE_GATES)):
            continue
        if _calls_worker_claims(route.endpoint):
            continue
        unguarded.extend(
            f"{method} {route.path}"
            for method in sorted(route.methods)
            if (method, route.path) not in PUBLIC_ROUTES
        )
    return unguarded


def _served_routes() -> list[Any]:
    """Every route the main application serves, with include-time settings."""
    from cloud_agent.app import create_app

    return _flatten(create_app().routes)


async def test_every_route_a_session_can_reach_revalidates():
    """No route gets to skip this by being added later, or by being a read."""
    routes = _served_routes()
    served = {(method, route.path) for route in routes for method in route.methods}
    # The walk is not answering an empty question: owner reads and writes from
    # surfaces mounted in different places are all in it.
    for expected in (
        ("POST", "/v1/agent/jobs"),
        ("GET", "/v1/agent/jobs/{job_id}"),
        ("GET", "/v1/agent/mcp/connections"),
        ("GET", "/v1/agent/jobs/{job_id}/usage"),
        ("GET", "/v1/agent/skills"),
        ("POST", "/v1/agent/uploads"),
    ):
        assert expected in served, f"{expected} is not served; the walk cannot see it"
    stale = sorted(set(PUBLIC_ROUTES) - served)
    assert not stale, f"exempted but no longer served; drop the exemption: {stale}"

    unguarded = _unguarded(routes)
    assert not unguarded, (
        "these routes authenticate nothing that can go stale — wire them to a "
        f"revalidating gate or to a machine credential: {unguarded}"
    )


def _probe_app() -> FastAPI:
    app = FastAPI()

    @app.get("/v1/agent/stale-session")
    async def stale_session(user: dict[str, Any] = Depends(authenticate_agent_owner)):
        return user

    async def impostor() -> dict[str, Any]:
        return {}

    impostor.__name__ = require_agent_owner.__name__

    @app.post("/v1/agent/impostor", dependencies=[Depends(impostor)])
    async def impersonated():
        return {}

    @app.post("/v1/agent/worker/jobs/{job_id}/mentioned")
    async def mentioned(job_id: str, authorization: str | None = Header(None)):
        """Claims to be checked by _worker_claims, which it never calls."""
        return {"job_id": job_id}

    @app.post("/v1/agent/worker/jobs/{job_id}/checked")
    async def checked(job_id: str, authorization: str | None = Header(None)):
        claims = _worker_claims(authorization, job_id)
        return {"job_id": job_id, "claims": claims}

    return app


async def test_the_walk_sees_a_read_a_name_and_a_mention_for_what_they_are():
    """Negative cases for the check above, which passes on the tree either way."""
    unguarded = _unguarded(_flatten(_probe_app().routes))

    assert sorted(unguarded) == [
        "GET /v1/agent/stale-session",
        "POST /v1/agent/impostor",
        "POST /v1/agent/worker/jobs/{job_id}/mentioned",
    ]


@pytest.fixture()
def admin_env(monkeypatch):
    use_session_secret(monkeypatch)
    monkeypatch.setenv("ADMIN_TOKEN", "the-machine-token")


@pytest.mark.parametrize(
    "permissions, expected", [([], 403), (["agent.use"], 403), (["agent.use", "agent.admin"], 200)]
)
async def test_admin_permission_is_scoped_separately(admin_env, permissions, expected):
    directory = _Directory(permissions)
    async with AsyncClient(
        transport=ASGITransport(app=_app(directory)), base_url="https://test"
    ) as client:
        client.cookies.set(LOCAL_SESSION_COOKIE, SESSIONS.sign_in(_OWNER))
        response = await client.get("/admin/probe")
    assert response.status_code == expected
    assert directory.asked == [_OWNER]
    if expected == 200:
        assert response.json()["actor"] == f"admin:{_OWNER}"


async def test_the_machine_token_stays_independent_of_directory_permissions(admin_env):
    directory = _Directory(outage=True)
    app = _app(directory)
    app.dependency_overrides[get_storage] = lambda: None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        response = await client.post(
            "/admin/probe", headers={"Authorization": "Bearer the-machine-token"}
        )
    assert response.status_code == 200
    assert response.json()["actor"] == "admin-token"
    assert directory.asked == []


@pytest.fixture(autouse=True)
def _configured_identity_issuer(monkeypatch):
    monkeypatch.setenv("GATEWAY_ISSUER", "https://directory.example")
