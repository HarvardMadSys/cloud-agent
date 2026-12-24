"""The admin door for named admin tokens and the shared ``ADMIN_TOKEN``.

``verify_admin_access`` admits a named token only while it is unexpired and
unrevoked, its scope allows the route, and its owner is still an
administrator; every other case is a refusal, and most cases here assert one.
The shared recovery token keeps working, and each use of it is recorded, once
per client per hour, and alerted. A client is its address, or, behind a proxy
or a tunnel, that address and its User-Agent. The SQL behind both is pinned
against Postgres in ``tests/integration/storage/test_admin_token_store.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.owners import use_session_secret

from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.accounts.tokens import admin_token_hash, new_admin_token
from cloud_agent.api import admin_compute, admin_token_access, deps
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.application import detached_work

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
OWNER = "acct_owner"
SHARED = "shared-recovery-token-for-tests"


class FakeTokens:
    """Holds tokens by the hash of their secret and remembers what it was asked."""

    def __init__(self) -> None:
        self.rows: dict[bytes, dict[str, Any]] = {}
        self.lookups = 0
        self.uses: list[dict[str, Any]] = []
        self.shared: list[dict[str, Any]] = []
        self.fail_lookup = False
        self.fail_note = False
        self.fail_shared = False
        self.shared_unreachable = False
        self.shared_answer: str | None = "recorded"

    def add(self, *, scope: str = "read", **over: Any) -> str:
        secret = new_admin_token()
        token_hash = admin_token_hash(secret)
        assert token_hash is not None
        self.rows[token_hash] = {
            "id": f"atk_{len(self.rows) + 1}",
            "name": "deploy-bot",
            "scope": scope,
            "owner_account_id": OWNER,
            "expires_at": NOW + timedelta(days=30),
            "revoked_at": None,
            "last_used_at": None,
            "last_used_ip": None,
            "now": NOW,
            **over,
        }
        return secret

    async def token_by_hash(self, token_hash: bytes) -> dict[str, Any] | None:
        self.lookups += 1
        if self.fail_lookup:
            raise ConnectionError("database unavailable")
        row = self.rows.get(token_hash)
        return dict(row) if row is not None else None

    async def note_token_use(self, *, token_id: str, address: str, since: datetime) -> None:
        if self.fail_note:
            raise ConnectionError("database unavailable")
        self.uses.append({"token_id": token_id, "address": address, "since": since})

    async def record_shared_token_use(
        self,
        *,
        admin_ip: str,
        user_agent_hash: str | None,
        details: dict[str, Any],
        window_s: int,
    ) -> str | None:
        if self.shared_unreachable:
            raise ConnectionError("database unavailable")
        self.shared.append(
            {
                "admin_ip": admin_ip,
                "user_agent_hash": user_agent_hash,
                "details": details,
                "window_s": window_s,
            }
        )
        # As the Postgres store does: a row that could not be written is None.
        return None if self.fail_shared else self.shared_answer


class Owners:
    """Each account holds the permissions given it; an unknown one cannot sign in."""

    def __init__(self) -> None:
        self.permissions: dict[str, list[str]] = {OWNER: ["agent.use", "agent.admin"]}

    async def agent_access(self, user_id: str) -> dict[str, Any]:
        if user_id not in self.permissions:
            raise OwnerDirectoryError(
                "unavailable", status_code=403, error_type="subject_unavailable"
            )
        held = self.permissions[user_id]
        return {"user_id": user_id, "allowed": bool(held), "permissions": held}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    use_session_secret(monkeypatch)
    monkeypatch.setenv(deps.ENV_ADMIN_TOKEN, SHARED)
    monkeypatch.delenv("AGENT_TRUST_PROXY_HEADERS", raising=False)
    monkeypatch.delenv("AGENT_ALERT_WEBHOOK_URL", raising=False)


@pytest_asyncio.fixture()
async def door():
    tokens = FakeTokens()
    app = FastAPI()
    app.state.storage = SimpleNamespace(admin_tokens=tokens)
    app.state.owners = Owners()

    @app.get("/admin/agent/runner-hosts")
    async def hosts(actor: str = Depends(verify_admin_access)) -> dict[str, str]:
        return {"actor": actor}

    @app.post("/admin/agent/runner-hosts/{host}/drain")
    async def drain(host: str, actor: str = Depends(verify_admin_access)) -> dict[str, str]:
        return {"actor": actor}

    @app.post("/admin/agent/servers")
    async def add_server(actor: str = Depends(verify_admin_access)) -> dict[str, str]:
        return {"actor": actor}

    @app.patch("/v1/admin/accounts/{account_id}")
    async def change_account(
        account_id: str, actor: str = Depends(verify_admin_access)
    ) -> dict[str, str]:
        return {"actor": actor}

    @app.post("/admin/agent/admin-tokens")
    async def create_token(actor: str = Depends(verify_admin_access)) -> dict[str, str]:
        return {"actor": actor}

    transport = ASGITransport(app=app, client=("203.0.113.9", 51234))
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        yield SimpleNamespace(client=client, tokens=tokens, app=app)


def _from(app: FastAPI, address: str) -> AsyncClient:
    """A client whose requests reach ``app`` from ``address``."""
    transport = ASGITransport(app=app, client=(address, 40001))
    return AsyncClient(transport=transport, base_url="https://test")


def _bearer(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def _error(response) -> str:
    return response.json()["detail"]["error"]["type"]


# ── Named tokens ───────────────────────────────────────────────────────


async def test_a_valid_token_acts_as_itself_and_its_use_is_noted(door) -> None:
    secret = door.tokens.add(scope="read")

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))

    assert response.status_code == 200
    assert response.json() == {"actor": "token:atk_1"}
    assert door.tokens.uses == [
        {
            "token_id": "atk_1",
            "address": "203.0.113.9",
            "since": NOW - admin_token_access.USE_NOTE_INTERVAL,
        }
    ]


async def test_a_deploy_token_holds_the_fence(door) -> None:
    secret = door.tokens.add(scope="deploy")

    response = await door.client.post(
        "/admin/agent/runner-hosts/rtx/drain", headers=_bearer(secret)
    )

    assert response.status_code == 200
    assert response.json() == {"actor": "token:atk_1"}


async def test_a_scope_that_does_not_name_the_route_is_refused(door) -> None:
    read = door.tokens.add(scope="read")
    deploy = door.tokens.add(scope="deploy")

    drain = await door.client.post("/admin/agent/runner-hosts/rtx/drain", headers=_bearer(read))
    add = await door.client.post("/admin/agent/servers", headers=_bearer(deploy))

    assert drain.status_code == 403
    assert _error(drain) == "admin_token_scope"
    message = drain.json()["detail"]["error"]["message"]
    assert "POST /admin/agent/runner-hosts/{host}/drain" in message
    assert add.status_code == 403
    assert door.tokens.uses == []


async def test_no_token_changes_an_account_or_makes_a_token(door) -> None:
    secret = door.tokens.add(scope="servers")

    change = await door.client.patch("/v1/admin/accounts/acct_x", headers=_bearer(secret))
    create = await door.client.post("/admin/agent/admin-tokens", headers=_bearer(secret))

    assert (change.status_code, _error(change)) == (403, "admin_token_scope")
    assert (create.status_code, _error(create)) == (403, "admin_token_scope")


async def test_an_expired_token_is_refused(door) -> None:
    secret = door.tokens.add(expires_at=NOW)

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))

    assert (response.status_code, _error(response)) == (401, "admin_token_expired")
    assert door.tokens.uses == []


async def test_a_revoked_token_is_refused(door) -> None:
    secret = door.tokens.add(revoked_at=NOW - timedelta(minutes=1))

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))

    assert (response.status_code, _error(response)) == (401, "admin_token_revoked")


async def test_a_token_whose_owner_is_no_longer_an_administrator_is_refused(door) -> None:
    secret = door.tokens.add()
    door.app.state.owners.permissions[OWNER] = ["agent.use"]

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))

    assert (response.status_code, _error(response)) == (403, "admin_token_owner_not_admin")


async def test_a_token_whose_owner_cannot_sign_in_is_refused(door) -> None:
    """A suspended or deleted owner reads as no access at all."""
    secret = door.tokens.add(owner_account_id="acct_gone")

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))

    assert (response.status_code, _error(response)) == (403, "admin_token_owner_not_admin")


async def test_an_unknown_token_is_refused(door) -> None:
    response = await door.client.get(
        "/admin/agent/runner-hosts", headers=_bearer(new_admin_token())
    )

    assert response.status_code == 401
    assert door.tokens.lookups == 1


async def test_a_malformed_token_is_refused_without_a_lookup(door) -> None:
    response = await door.client.get(
        "/admin/agent/runner-hosts", headers=_bearer("caat1.too-short")
    )

    assert response.status_code == 401
    assert door.tokens.lookups == 0


async def test_without_a_store_a_token_cannot_be_checked(door) -> None:
    secret = door.tokens.add()
    door.app.state.storage = SimpleNamespace()

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))

    assert response.status_code == 503


async def test_a_store_that_cannot_answer_refuses_with_a_retry(door) -> None:
    secret = door.tokens.add()
    door.tokens.fail_lookup = True

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))

    assert response.status_code == 503
    assert response.headers["retry-after"]


async def test_a_recent_use_from_the_same_address_is_not_noted_again(door) -> None:
    secret = door.tokens.add(last_used_at=NOW - timedelta(seconds=5), last_used_ip="203.0.113.9")
    elsewhere = door.tokens.add(
        last_used_at=NOW - timedelta(seconds=5), last_used_ip="198.51.100.4"
    )

    await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))
    await door.client.get("/admin/agent/runner-hosts", headers=_bearer(elsewhere))

    assert [use["token_id"] for use in door.tokens.uses] == ["atk_2"]


async def test_a_use_that_cannot_be_noted_does_not_fail_the_request(door) -> None:
    secret = door.tokens.add()
    door.tokens.fail_note = True

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(secret))

    assert response.status_code == 200


# ── The shared recovery token ──────────────────────────────────────────


async def test_the_shared_token_still_works_and_is_recorded_once_per_window(door, caplog) -> None:
    caplog.set_level(logging.WARNING, logger="cloud_agent.api.admin_token_access")

    first = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))
    second = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))

    assert first.json() == second.json() == {"actor": "admin-token"}
    assert door.tokens.shared == [
        {
            "admin_ip": "203.0.113.9",
            "user_agent_hash": None,
            "details": {"method": "GET", "route": "/admin/agent/runner-hosts", "window_s": 3600},
            "window_s": 3600,
        }
    ]
    alerts = [r for r in caplog.records if r.getMessage() == "admin_token_shared_use"]
    assert len(alerts) == 1


async def test_a_read_the_database_already_covers_is_not_alerted(door, caplog) -> None:
    """Another control plane recorded this address within the hour."""
    caplog.set_level(logging.WARNING, logger="cloud_agent.api.admin_token_access")
    door.tokens.shared_answer = "covered"

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))

    assert response.status_code == 200
    assert len(door.tokens.shared) == 1
    assert not [r for r in caplog.records if r.getMessage() == "admin_token_shared_use"]


async def test_every_write_with_the_shared_token_is_alerted(door, caplog) -> None:
    caplog.set_level(logging.WARNING, logger="cloud_agent.api.admin_token_access")

    for _ in range(2):
        response = await door.client.post(
            "/admin/agent/runner-hosts/rtx/drain", headers=_bearer(SHARED)
        )
        assert response.json() == {"actor": "admin-token"}

    assert len(door.tokens.shared) == 1
    alerts = [r for r in caplog.records if r.getMessage() == "admin_token_shared_use"]
    assert [(r.method, r.route) for r in alerts] == [
        ("POST", "/admin/agent/runner-hosts/{host}/drain")
    ] * 2


async def test_a_server_setup_with_the_shared_token_is_recorded_once(door, caplog) -> None:
    """The edge asks first, and the route confirms its caller before the body and again after."""
    caplog.set_level(logging.WARNING, logger="cloud_agent.api.admin_token_access")
    door.app.state.compute_commands = object()
    door.app.include_router(admin_compute.router)
    path = "/admin/agent/compute-deployment-profiles"

    question = await door.client.post(f"{path}/access", headers=_bearer(SHARED))
    assert question.status_code == 204
    assert not door.tokens.shared
    # The body is refused only after the second confirmation.
    sent = await door.client.post(path, headers=_bearer(SHARED), json={})
    assert sent.status_code == 422

    assert [use["details"]["route"] for use in door.tokens.shared] == [path]
    alerts = [r for r in caplog.records if r.getMessage() == "admin_token_shared_use"]
    assert [(r.method, r.route) for r in alerts] == [("POST", path)]


async def test_a_named_token_is_looked_up_once_for_a_server_setup(door) -> None:
    door.app.include_router(admin_compute.router)
    secret = door.tokens.add(scope="servers")

    for path in ("compute-deployment-profiles/access", "compute-deployment-profiles"):
        refused = await door.client.post(f"/admin/agent/{path}", headers=_bearer(secret), json={})
        assert refused.status_code == 403
    assert door.tokens.lookups == 2


async def test_a_use_that_cannot_be_recorded_is_asked_again_next_time(door, caplog) -> None:
    """The store answers ``None`` when its audit row could not be written."""
    caplog.set_level(logging.WARNING, logger="cloud_agent.api.admin_token_access")
    door.tokens.fail_shared = True

    first = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))
    door.tokens.fail_shared = False
    second = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))
    third = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))

    assert first.status_code == second.status_code == third.status_code == 200
    # The failed use was asked about again; the recorded one covers the hour.
    assert len(door.tokens.shared) == 2
    unrecorded = [
        r for r in caplog.records if r.getMessage() == "admin_token_shared_use_unrecorded"
    ]
    assert [(r.address, r.method, r.route) for r in unrecorded] == [
        ("203.0.113.9", "GET", "/admin/agent/runner-hosts")
    ]
    alerts = [r for r in caplog.records if r.getMessage() == "admin_token_shared_use"]
    assert len(alerts) == 1


async def test_a_store_that_cannot_be_reached_is_asked_again_next_time(door) -> None:
    door.tokens.shared_unreachable = True

    first = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))
    door.tokens.shared_unreachable = False
    await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))

    assert first.status_code == 200
    assert len(door.tokens.shared) == 1


async def test_behind_a_proxy_each_user_agent_has_its_own_window(door) -> None:
    """A private address is a proxy's or a tunnel's: a second client there is still recorded."""
    async with _from(door.app, "10.0.0.5") as proxied:
        for agent in ("monitor/1.0", "monitor/1.0", "curl/8.5.0"):
            response = await proxied.get(
                "/admin/agent/runner-hosts", headers={**_bearer(SHARED), "User-Agent": agent}
            )
            assert response.status_code == 200

    assert [(use["admin_ip"], use["user_agent_hash"]) for use in door.tokens.shared] == [
        ("10.0.0.5", hashlib.sha256(b"monitor/1.0").hexdigest()[:16]),
        ("10.0.0.5", hashlib.sha256(b"curl/8.5.0").hexdigest()[:16]),
    ]


async def test_a_public_address_has_one_window_whatever_its_user_agent(door) -> None:
    for agent in ("monitor/1.0", "curl/8.5.0"):
        await door.client.get(
            "/admin/agent/runner-hosts", headers={**_bearer(SHARED), "User-Agent": agent}
        )

    assert [(use["admin_ip"], use["user_agent_hash"]) for use in door.tokens.shared] == [
        ("203.0.113.9", None)
    ]


@pytest.mark.parametrize(
    ("address", "per_user_agent"),
    [
        ("203.0.113.9", False),
        ("2001:db8::7", False),
        ("127.0.0.1", True),
        ("192.168.1.20", True),
        ("fd00::1", True),
        ("unknown", True),
    ],
)
async def test_an_address_no_client_owns_is_told_apart_by_user_agent(
    address: str, per_user_agent: bool
) -> None:
    request = SimpleNamespace(headers={"user-agent": "deploy-script/2"})

    found = admin_token_access.user_agent_hash(request, address)  # type: ignore[arg-type]

    assert (found is not None) is per_user_agent
    if per_user_agent:
        assert found == hashlib.sha256(b"deploy-script/2").hexdigest()[:16]


async def test_without_a_store_the_shared_token_still_works(door) -> None:
    door.app.state.storage = None

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))

    assert response.json() == {"actor": "admin-token"}


async def test_a_recorded_use_is_sent_to_the_alert_webhook(door, monkeypatch) -> None:
    sent: list[tuple[str, dict[str, str]]] = []

    async def deliver(event: str, details: dict[str, str]) -> None:
        sent.append((event, details))

    monkeypatch.setenv("AGENT_ALERT_WEBHOOK_URL", "https://hooks.example.test/alert")
    monkeypatch.setattr("cloud_agent.deployment.operational_health.deliver_event", deliver)

    await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))
    await asyncio.gather(*detached_work.under_way)

    assert sent == [
        (
            "admin_token_shared_use",
            {"address": "203.0.113.9", "method": "GET", "route": "/admin/agent/runner-hosts"},
        )
    ]


async def test_a_webhook_that_fails_does_not_log_its_message(door, monkeypatch, caplog) -> None:
    caplog.set_level(logging.WARNING, logger="cloud_agent.api.admin_token_access")

    async def deliver(event: str, details: dict[str, str]) -> None:
        raise RuntimeError("https://hooks.example.test/secret-path refused")

    monkeypatch.setenv("AGENT_ALERT_WEBHOOK_URL", "https://hooks.example.test/secret-path")
    monkeypatch.setattr("cloud_agent.deployment.operational_health.deliver_event", deliver)

    response = await door.client.get("/admin/agent/runner-hosts", headers=_bearer(SHARED))
    await asyncio.gather(*detached_work.under_way)

    assert response.status_code == 200
    failed = [r for r in caplog.records if r.getMessage() == "admin_token_alert_delivery_failed"]
    assert [r.error_type for r in failed] == ["RuntimeError"]
    assert "secret-path" not in caplog.text
