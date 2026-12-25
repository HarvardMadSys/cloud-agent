"""The control plane's half of an owner's sign-in kept across their chats."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cloud_agent import settings
from cloud_agent.api import kept_logins as kept_logins_api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.application.kept_logins import (
    claim_kept_login,
    keep_chat_login,
    keep_terminal_sign_in,
    keeps_sign_in,
    kept_login_cipher,
    kept_sign_in_runtimes,
    owner_kept_logins,
)
from cloud_agent.application.model_connections import model_connection_cipher
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.subscriptions import enabled_key
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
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


def _offered(runtime: str = "codex", *, key: bool = True) -> dict[str, Any]:
    changes: dict[str, Any] = {
        enabled_key(runtime): True,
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
        self.owner_kept: list[dict[str, Any]] = []
        self.snapshots: list[dict[str, Any]] = []
        self.upserted_snapshots: list[dict[str, Any]] = []
        self.job_snapshots: list[dict[str, Any]] = []
        self.deleted_snapshots: list[tuple[str, str]] = []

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

    async def keep_owner_login(self, **values: Any) -> str:
        self.owner_kept.append(values)
        return self.outcome

    async def upsert_snapshot(self, **values: Any) -> None:
        self.upserted_snapshots.append(values)

    async def record_job_snapshot(self, **values: Any) -> bool:
        self.job_snapshots.append(values)
        return True

    async def record_job_rate_limit(self, **values: Any) -> bool:
        return True

    async def list_snapshots(self, *, user_id: str) -> list[dict[str, Any]]:
        return list(self.snapshots)

    async def delete_snapshot(self, *, user_id: str, runtime: str) -> bool:
        self.deleted_snapshots.append((user_id, runtime))
        return True


class _Store:
    def __init__(self, logins: _Logins) -> None:
        self.subscription_logins = logins


def test_a_sign_in_is_kept_wherever_its_agent_is_offered_with_no_switch(deployment) -> None:
    assert not keeps_sign_in("codex") and kept_sign_in_runtimes() == []
    deployment(_offered())
    assert keeps_sign_in("codex") and kept_sign_in_runtimes() == ["codex"]
    assert not any(key.endswith(".keep_sign_in") for key in settings.SETTINGS_BY_KEY)
    # Never for an agent whose vendor forbids it, even where it is offered.
    for runtime in ("claude-code", "antigravity"):
        deployment(_offered(runtime))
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
    # The agent's subscription paused: nothing is kept meanwhile.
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
    logins.rows = [{"runtime": "codex"}, {"runtime": "grok"}]
    assert await owner_kept_logins(_Store(logins), user_id="owner") == [
        {"runtime": "codex", "agent": "Codex", "account": "ChatGPT"}
    ]


class _Host:
    """A sandbox manager holding a chat's new sign-in, or none."""

    def __init__(self, answer: dict[str, Any], *, give_back_fails: bool = False) -> None:
        self.answer = answer
        self.give_back_fails = give_back_fails
        self.calls: list[dict[str, Any]] = []

    async def new_sign_in(self, thread_id: str, **values: Any) -> dict[str, Any]:
        self.calls.append({"thread_id": thread_id, **values})
        if values.get("give_back") is None:
            return self.answer
        if self.give_back_fails:
            raise SandboxManagerError(503, "unavailable")
        return {"changed": False}


class _FailingLogins(_Logins):
    async def keep_owner_login(self, **values: Any) -> str:
        raise ConnectionError("the database went away mid-commit")


_CHAT = {"user_id": "owner", "job_id": "ajob_1", "thread_id": "athr_1", "slot_id": 2}
_TAKE = {"thread_id": "athr_1", "runtime_id": "codex", "slot_id": 2}
_NEW = {"changed": True, "content": _CONTENT, "digest": _DIGEST}


@pytest.mark.asyncio
async def test_a_terminal_sign_in_is_kept_at_once_marked_as_it_is_taken(deployment) -> None:
    # Not offered: the chat is not even read.
    host, logins = _Host(_NEW), _Logins()
    assert not await keep_terminal_sign_in(_Store(logins), host, runtime="codex", **_CHAT)
    assert host.calls == [] and logins.owner_kept == []
    deployment(_offered())
    assert await keep_terminal_sign_in(_Store(logins), host, runtime="codex", **_CHAT)
    (stored,) = logins.owner_kept
    assert (stored["user_id"], stored["job_id"], stored["digest"]) == ("owner", "ajob_1", _DIGEST)
    assert kept_login_cipher(_KEY).decrypt(stored["ciphertext"]) == _CONTENT
    # The host marked the chat as it handed the sign-in over: nothing more to send.
    assert host.calls == [_TAKE]


@pytest.mark.asyncio
async def test_a_terminal_sign_in_certainly_not_stored_is_given_back(deployment) -> None:
    deployment(_offered())
    # No new sign-in in the chat: nothing is stored or given back.
    host, logins = _Host({"changed": False}), _Logins()
    assert not await keep_terminal_sign_in(_Store(logins), host, runtime="codex", **_CHAT)
    assert logins.owner_kept == [] and host.calls == [_TAKE]
    # Not stored (not the owner's job, say): marked new again, for the turn's end.
    host = _Host(_NEW)
    assert not await keep_terminal_sign_in(
        _Store(_Logins(outcome="lease_lost")), host, runtime="codex", **_CHAT
    )
    assert host.calls == [_TAKE, {**_TAKE, "give_back": _DIGEST}]
    # Not a whole login: never stored, and given back.
    torn = _Host({"changed": True, "content": encode_login(_FILE[:20]), "digest": "e" * 64})
    logins = _Logins()
    assert not await keep_terminal_sign_in(_Store(logins), torn, runtime="codex", **_CHAT)
    assert logins.owner_kept == [] and torn.calls[-1]["give_back"] == "e" * 64
    # A give-back that fails is only logged.
    failing = _Host(_NEW, give_back_fails=True)
    assert not await keep_terminal_sign_in(
        _Store(_Logins(outcome="lease_lost")), failing, runtime="codex", **_CHAT
    )
    # A store that may have committed keeps its mark: the chat's next start decides.
    host = _Host(_NEW)
    with pytest.raises(ConnectionError):
        await keep_terminal_sign_in(_Store(_FailingLogins()), host, runtime="codex", **_CHAT)
    assert host.calls == [_TAKE]
    # Never for an agent whose vendor forbids keeping it.
    deployment(_offered("claude-code"))
    host = _Host(_NEW)
    assert not await keep_terminal_sign_in(_Store(_Logins()), host, runtime="claude-code", **_CHAT)
    assert host.calls == []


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
    logins.rows = [{"runtime": "codex"}]
    with _client(_Store(logins)) as client:
        listed = client.get("/v1/agent/subscription-logins")
        assert listed.json() == {
            "kept": [
                {
                    "runtime": "codex",
                    "agent": "Codex",
                    "account": "ChatGPT",
                }
            ],
            "snapshots": [],
        }
        assert listed.headers["cache-control"] == "no-store"
        assert client.delete("/v1/agent/subscription-logins/codex").status_code == 204
        # Nothing kept, or an agent whose sign-in is never kept.
        assert client.delete("/v1/agent/subscription-logins/grok").status_code == 404
        assert client.delete("/v1/agent/subscription-logins/claude-code").status_code == 404
        # No route answers the file itself.
        assert client.get("/v1/agent/subscription-logins/codex").status_code == 405
    assert logins.forgotten == [("owner", "codex"), ("owner", "grok")]
    assert logins.deleted_snapshots == [("owner", "codex")]
