"""The control plane's half of an owner's sign-in kept across their chats.

Whether the deployment keeps an agent's sign-in, what a claim hands over,
the host's upload and the owner's list and forget. The stored file is
encrypted in a domain of its own, and no route answers it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cloud_agent import settings
from cloud_agent.api import admin_settings, kept_logins as kept_logins_api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage, verify_admin_access
from cloud_agent.application.kept_logins import (
    claim_kept_login,
    keep_chat_login,
    keeps_sign_in,
    kept_login_cipher,
    kept_sign_in_runtimes,
    owner_kept_logins,
    purge_unkept_logins,
)
from cloud_agent.application.model_connections import model_connection_cipher
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.subscriptions import enabled_key, keep_key, models_key
from cloud_agent.tokens import ENV_SIGNING_SECRET, mint_worker_token
from cloud_agent_shared.kept_logins import KeptLogin, encode_login, login_digest

_KEY = "unit-test-user-credential-key-" + "0" * 16
_FILE = b'{"tokens": {"refresh_token": "owner-refresh-token-0123456789"}}'
_CONTENT = encode_login(_FILE)
_DIGEST = login_digest(_FILE)
_WHEN = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
_SIGNING = "kept-login-test-worker-signing-secret-0123456789"


@pytest.fixture(autouse=True)
def deployment(monkeypatch):
    """Install committed settings snapshots, and restore the process state after."""
    # The credential key is a secret setting, stored encrypted under this one.
    monkeypatch.setenv(
        "AGENT_SETTINGS_ENCRYPTION_KEY", "kept-login-test-settings-key-over-32-bytes"
    )
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    revision = 0

    def save(changes: dict[str, Any]) -> None:
        nonlocal revision
        revision += 1
        settings.apply_settings(revision, settings.encode_changes(changes))

    return save


def _offered(runtime: str = "codex", *, keep: bool = True, key: bool = True) -> dict[str, Any]:
    changes: dict[str, Any] = {
        enabled_key(runtime): True,
        models_key(runtime): "model-a",
        keep_key(runtime): keep,
    }
    if key:
        changes["source_control_encryption_key"] = _KEY
    # What signs the worker tokens, read from the same settings once they load.
    changes["control_signing_secret"] = _SIGNING
    return changes


class _Logins:
    def __init__(self, row: dict[str, Any] | None = None, outcome: str = "kept") -> None:
        self.row = row
        self.outcome = outcome
        self.rows: list[dict[str, Any]] = []
        self.kept: list[dict[str, Any]] = []
        self.forgotten: list[tuple[str, str]] = []
        self.purged: list[list[str]] = []

    async def kept_login(self, *, user_id: str, runtime: str) -> dict[str, Any] | None:
        return self.row

    async def keep_login(self, **values: Any) -> str:
        self.kept.append(values)
        return self.outcome

    async def list_kept_logins(self, *, user_id: str) -> list[dict[str, Any]]:
        return self.rows

    async def forget_login(self, *, user_id: str, runtime: str) -> bool:
        self.forgotten.append((user_id, runtime))
        return any(row["runtime"] == runtime for row in self.rows)

    async def purge_logins(self, *, runtimes: list[str]) -> int:
        self.purged.append(list(runtimes))
        return 0


class _Store:
    def __init__(self, logins: _Logins) -> None:
        self.subscription_logins = logins


def test_a_sign_in_is_kept_only_where_the_administrator_turned_it_on(deployment) -> None:
    assert not keeps_sign_in("codex") and kept_sign_in_runtimes() == []
    deployment(_offered(keep=False))
    assert not keeps_sign_in("codex")
    deployment(_offered())
    assert keeps_sign_in("codex") and kept_sign_in_runtimes() == ["codex"]
    # Never for an agent whose vendor forbids it: it has no switch at all.
    for runtime in ("claude-code", "antigravity"):
        assert keep_key(runtime) not in settings.SETTINGS_BY_KEY
        assert not keeps_sign_in(runtime)
    # Nor for an agent no longer offered on owners' subscriptions.
    deployment({enabled_key("codex"): False})
    assert not keeps_sign_in("codex")


@pytest.mark.asyncio
async def test_a_claim_hands_over_what_is_kept_for_its_owner(deployment) -> None:
    cipher = kept_login_cipher(_KEY)
    claim = {"user_id": "owner", "runtime": "codex"}
    # Not kept: the claim says so, so a chat drops a copy it holds; nothing is read.
    off = KeptLogin(runtime="codex", state="off")
    assert await claim_kept_login(_Store(_Logins(row={"never": "read"})), **claim) == off
    # Kept, but nothing can be encrypted: the turn runs on its chat's own sign-in.
    deployment(_offered(key=False))
    assert await claim_kept_login(_Store(_Logins(row={"never": "read"})), **claim) is None
    deployment(_offered())
    assert await claim_kept_login(_Store(_Logins()), **claim) == KeptLogin(
        runtime="codex", state="none"
    )
    forgotten = {"login_ciphertext": None, "login_digest": None, "updated_at": _WHEN}
    assert await claim_kept_login(_Store(_Logins(forgotten)), **claim) == KeptLogin(
        runtime="codex", state="forgotten"
    )
    row = {"login_ciphertext": cipher.encrypt(_CONTENT), "login_digest": _DIGEST}
    kept = await claim_kept_login(_Store(_Logins(row)), **claim)
    assert kept == KeptLogin(runtime="codex", state="kept", content=_CONTENT, digest=_DIGEST)
    # Stored under another key, it reads as nothing kept, and the chat's own replaces it.
    stale = {"login_ciphertext": kept_login_cipher("x" * 46).encrypt(_CONTENT), **row}
    stale["login_ciphertext"] = kept_login_cipher("x" * 46).encrypt(_CONTENT)
    assert (await claim_kept_login(_Store(_Logins(stale)), **claim)).state == "none"
    # Never for an agent whose vendor forbids keeping its sign-in.
    for runtime in ("claude-code", "antigravity"):
        never = _Store(_Logins(row={"never": "read"}))
        assert await claim_kept_login(never, user_id="owner", runtime=runtime) is None
    # The agent's subscription paused, its keep switch still on: nothing is kept meanwhile.
    deployment({**_offered(), enabled_key("codex"): False})
    assert await claim_kept_login(_Store(_Logins(row)), **claim) == off


@pytest.mark.asyncio
async def test_a_chats_copy_is_stored_encrypted_in_a_domain_of_its_own(deployment) -> None:
    logins = _Logins()
    fence = {"job_id": "ajob_1", "attempt_id": 7, "lease_generation": 3, "runtime": "codex"}
    # Not kept: nothing is stored.
    assert (
        await keep_chat_login(_Store(logins), content=_CONTENT, base_digest=None, **fence) is None
    )
    assert logins.kept == []
    deployment(_offered())
    outcome = await keep_chat_login(_Store(logins), content=_CONTENT, base_digest="b" * 64, **fence)
    assert outcome == "kept"
    (stored,) = logins.kept
    assert {name: stored[name] for name in fence} == fence
    assert (stored["digest"], stored["base_digest"]) == (_DIGEST, "b" * 64)
    assert _CONTENT not in stored["ciphertext"]
    assert kept_login_cipher(_KEY).decrypt(stored["ciphertext"]) == _CONTENT
    # No other credential's cipher reads it.
    with pytest.raises(CredentialCipherError):
        model_connection_cipher(_KEY).decrypt(stored["ciphertext"])
    with pytest.raises(ValueError):
        await keep_chat_login(_Store(logins), content="not base64!", base_digest=None, **fence)
    # A file cut short as its CLI rewrote it is no login: never stored.
    torn = encode_login(_FILE[:20])
    with pytest.raises(ValueError):
        await keep_chat_login(_Store(logins), content=torn, base_digest=None, **fence)


@pytest.mark.asyncio
async def test_an_owner_sees_only_the_agents_whose_sign_in_is_still_kept(deployment) -> None:
    deployment(_offered())
    logins = _Logins()
    logins.rows = [
        {"runtime": "codex", "updated_at": _WHEN},
        {"runtime": "grok", "updated_at": _WHEN},
    ]
    assert await owner_kept_logins(_Store(logins), user_id="owner") == [
        {"runtime": "codex", "agent": "Codex", "account": "ChatGPT", "kept_at": _WHEN}
    ]


@pytest.mark.asyncio
async def test_only_turning_keeping_off_forgets_that_agents_kept_sign_ins(deployment) -> None:
    logins = _Logins()
    await purge_unkept_logins(_Store(logins))
    deployment(_offered())
    await purge_unkept_logins(_Store(logins))
    # Pausing the agent's subscription forgets nothing: the sign-ins are there
    # again once it is back.
    deployment({**_offered(), enabled_key("codex"): False})
    await purge_unkept_logins(_Store(logins))
    assert logins.purged == [["codex", "grok", "muse"], ["grok", "muse"], ["grok", "muse"]]


def _client(store: _Store) -> TestClient:
    app = FastAPI()
    app.include_router(kept_logins_api.worker_router)
    app.include_router(kept_logins_api.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "owner"}
    return TestClient(app)


@pytest.fixture
def worker(monkeypatch) -> dict[str, str]:
    monkeypatch.setenv(ENV_SIGNING_SECRET, _SIGNING)
    token = mint_worker_token(job_id="ajob_1", attempt_id=7, lease_generation=3)
    return {"Authorization": f"Bearer {token}"}


_UPLOAD = "/v1/agent/worker/jobs/ajob_1/subscription-login"


@pytest.mark.parametrize(
    ("outcome", "status", "answer"),
    [
        ("kept", 200, {"kept": True}),
        ("conflict", 200, {"kept": False}),
        ("lease_lost", 409, None),
        ("not_subscription", 422, None),
    ],
)
def test_the_host_upload_says_whether_it_was_kept(deployment, worker, outcome, status, answer):
    deployment(_offered())
    logins = _Logins(outcome=outcome)
    with _client(_Store(logins)) as client:
        response = client.post(
            _UPLOAD, headers=worker, json={"runtime": "codex", "content": _CONTENT}
        )
    assert response.status_code == status
    if answer is not None:
        assert response.json() == answer
    (stored,) = logins.kept
    assert (stored["job_id"], stored["attempt_id"], stored["lease_generation"]) == ("ajob_1", 7, 3)
    assert stored["base_digest"] is None
    assert response.headers["cache-control"] == "no-store"


def test_the_host_upload_is_fenced_bounded_and_never_echoed(deployment, worker) -> None:
    deployment(_offered())
    logins = _Logins()
    with _client(_Store(logins)) as client:
        assert (
            client.post(_UPLOAD, json={"runtime": "codex", "content": _CONTENT}).status_code == 401
        )
        other = client.post(
            "/v1/agent/worker/jobs/ajob_2/subscription-login",
            headers=worker,
            json={"runtime": "codex", "content": _CONTENT},
        )
        assert other.status_code == 409
        for body in (
            {"runtime": "codex", "content": _CONTENT, "base_digest": "not a digest"},
            {"runtime": "codex", "content": _CONTENT, "extra": "field"},
            {"runtime": "codex", "content": "x" * 100_000},
        ):
            refused = client.post(_UPLOAD, headers=worker, json=body)
            assert refused.status_code in {413, 422}
            assert _CONTENT not in refused.text and "x" * 64 not in refused.text
        invalid = client.post(
            _UPLOAD, headers=worker, json={"runtime": "codex", "content": "not base64!"}
        )
        assert invalid.status_code == 422
        assert invalid.json()["detail"]["error"]["type"] == "kept_login_invalid"
        assert "not base64!" not in invalid.text
    assert logins.kept == []


def test_a_deployment_that_keeps_nothing_answers_not_kept(worker) -> None:
    logins = _Logins()
    with _client(_Store(logins)) as client:
        response = client.post(
            _UPLOAD, headers=worker, json={"runtime": "codex", "content": _CONTENT}
        )
    assert response.json() == {"kept": False} and logins.kept == []


def test_an_owner_lists_and_forgets_kept_sign_ins_but_never_reads_one(deployment) -> None:
    deployment(_offered())
    logins = _Logins()
    logins.rows = [{"runtime": "codex", "updated_at": _WHEN}]
    with _client(_Store(logins)) as client:
        listed = client.get("/v1/agent/subscription-logins")
        assert listed.json() == {
            "kept": [
                {
                    "runtime": "codex",
                    "agent": "Codex",
                    "account": "ChatGPT",
                    "kept_at": "2026-12-09T12:00:00Z",
                }
            ]
        }
        assert listed.headers["cache-control"] == "no-store"
        assert client.delete("/v1/agent/subscription-logins/codex").status_code == 204
        # Nothing kept, or an agent whose sign-in is never kept.
        assert client.delete("/v1/agent/subscription-logins/grok").status_code == 404
        assert client.delete("/v1/agent/subscription-logins/claude-code").status_code == 404
        # No route answers the file itself.
        assert client.get("/v1/agent/subscription-logins/codex").status_code == 405
    assert logins.forgotten == [("owner", "codex"), ("owner", "grok")]


def test_saving_keeping_off_deletes_the_sign_ins_no_longer_kept(deployment) -> None:
    deployment(_offered())
    stored = settings.encode_changes(_offered())
    logins = _Logins()

    class _Settings:
        async def update_settings(self, changes, *, expected_revision=None):
            nonlocal stored
            previous, stored = dict(stored), {**stored, **changes}
            return 100, stored, previous

    store = SimpleNamespace(
        settings=_Settings(),
        audit=SimpleNamespace(record_admin_action=AsyncMock()),
        subscription_logins=logins,
    )
    app = FastAPI()
    app.include_router(admin_settings.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[verify_admin_access] = lambda: "admin"
    with TestClient(app) as client:
        response = client.put(
            "/admin/agent/settings", json={"settings": {keep_key("codex"): False}}
        )
    assert response.status_code == 200
    assert not keeps_sign_in("codex")
    assert logins.purged == [["codex", "grok", "muse"]]
