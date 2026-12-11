"""A phone number and the provider link are ways into an account: only its owner adds or removes one.

Over HTTP and real Postgres, with texts in memory and the identity provider
played as in ``test_provider_sign_in_flow``. A session proves a session, not
a person: one lifted from a shared computer could otherwise bind its holder's
own number, a sign-in that outlives any change of the password, then unlink
the provider of an account that has no other way in. So binding a number,
removing it and unlinking the provider are each confirmed as every other
change of how the account signs in: with the password, or for an account
without one a code sent to its own number, or for an account that signs in
only with the provider a recent sign-in with it.
"""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from tests.integration.servers.test_provider_sign_in_flow import (
    _browser,
    _configure,
    _continue_with,
    provider as provider,
    signing_key as signing_key,
)
from tests.support.local_accounts import (
    LOCAL_SECRET,
    PASSWORD,
    make_account,
    pool as pool,
)

from cloud_agent import settings
from cloud_agent.accounts import config
from cloud_agent.accounts.directory import LocalOwnerDirectory
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_PHONE = "+8613800138000"
_OTHER_PHONE = "+8613800138111"


class _Texts:
    configured = True

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_code(self, phone: str, code: str) -> bool:
        self.sent.append((phone, code))
        return True

    def code_for(self, phone: str) -> str:
        return next(code for number, code in reversed(self.sent) if number == phone)


@pytest_asyncio.fixture
async def env(pool, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-ways-in-flow-0")
    config._derived.cache_clear()
    _configure(**{"accounts.sms_enabled": True})
    from cloud_agent.app import create_app

    app = create_app()
    storage = Storage(pool)
    app.state.storage = storage
    app.state.owners = LocalOwnerDirectory(storage.local_accounts)
    app.state.sms_sender = _Texts()
    yield app
    settings.reset_settings()


async def _code(app, http, phone: str, purpose: str, pool) -> str:
    """Ask for a code to ``phone``, past the wait between two codes to one number."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_phone_codes SET created_at = NOW() - INTERVAL '2 minutes'"
        )
    asked = await http.post("/v1/auth/phone/code", json={"phone": phone, "purpose": purpose})
    assert asked.status_code == 200, asked.text
    return app.state.sms_sender.code_for(phone)


def _refusal(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]["error"]["type"]


async def _remove_phone(http, **proof: str) -> Any:
    return await http.request("DELETE", "/v1/auth/account/phone", json=proof)


async def _unlink(http, **proof: str) -> Any:
    return await http.request("DELETE", "/v1/auth/account/provider", json=proof)


async def _signed_in(app, http, email: str) -> str:
    account_id = await make_account(app.state.storage, email)
    signed_in = await http.post("/v1/auth/login", json={"identifier": email, "password": PASSWORD})
    assert signed_in.status_code == 200, signed_in.text
    return account_id


async def test_a_session_alone_cannot_bind_its_holders_number(env, pool):
    async with _browser(env) as http:
        await _signed_in(env, http, "ada@example.org")
        code = await _code(env, http, _PHONE, "bind", pool)

        unproven = await http.post("/v1/auth/account/phone", json={"phone": _PHONE, "code": code})
        wrong = await http.post(
            "/v1/auth/account/phone",
            json={"phone": _PHONE, "code": code, "password": "Wrong1Horse"},
        )
        # Refused before the code was spent: the same code binds once the owner is confirmed.
        bound = await http.post(
            "/v1/auth/account/phone", json={"phone": _PHONE, "code": code, "password": PASSWORD}
        )
        again = await http.post(
            "/v1/auth/account/phone",
            json={"phone": _OTHER_PHONE, "code": "123456", "password": PASSWORD},
        )

    assert _refusal(unproven) == (400, "wrong_password")
    assert _refusal(wrong) == (400, "wrong_password")
    assert bound.status_code == 200, bound.text
    assert bound.json()["phone"] == _PHONE
    assert _refusal(again) == (409, "phone_already_bound")


async def test_removing_a_number_is_proven_and_ends_the_sessions_it_opened(env, pool):
    async with _browser(env) as http, _browser(env) as elsewhere:
        account_id = await _signed_in(env, http, "bea@example.org")
        code = await _code(env, http, _PHONE, "bind", pool)
        await http.post(
            "/v1/auth/account/phone", json={"phone": _PHONE, "code": code, "password": PASSWORD}
        )
        login = await _code(env, elsewhere, _PHONE, "login", pool)
        opened = await elsewhere.post("/v1/auth/phone/login", json={"phone": _PHONE, "code": login})
        assert opened.status_code == 200, opened.text

        unproven = await _remove_phone(http)
        unsent = await http.delete("/v1/auth/account/phone")
        removed = await _remove_phone(http, password=PASSWORD)
        missing = await _remove_phone(http, password=PASSWORD)

        assert _refusal(unproven) == (400, "wrong_password")
        assert unsent.status_code == 415
        assert removed.status_code == 200, removed.text
        assert removed.json()["phone"] is None
        assert (await http.get("/v1/auth/account")).status_code == 200
        assert (await elsewhere.get("/v1/auth/account")).status_code == 401
        assert _refusal(missing) == (404, "phone_not_bound")

    # The number is free again: another account binds it.
    async with _browser(env) as http:
        await _signed_in(env, http, "cy@example.org")
        code = await _code(env, http, _PHONE, "bind", pool)
        rebound = await http.post(
            "/v1/auth/account/phone", json={"phone": _PHONE, "code": code, "password": PASSWORD}
        )
        assert rebound.status_code == 200, rebound.text
    async with pool.acquire() as conn:
        actions = await conn.fetch(
            "SELECT action FROM agent_admin_audit_log WHERE target_user_id = $1 ORDER BY id",
            account_id,
        )
    assert [row["action"] for row in actions][-2:] == [
        "agent.local_account.bind_phone",
        "agent.local_account.remove_phone",
    ]


async def test_a_phone_only_account_keeps_its_number(env, pool):
    async with _browser(env) as http:
        code = await _code(env, http, _PHONE, "signup", pool)
        created = await http.post(
            "/v1/auth/phone/signup", json={"phone": _PHONE, "code": code, "accepted_tos": True}
        )
        assert created.status_code == 201, created.text
        login = await _code(env, http, _PHONE, "login", pool)
        opened = await http.post("/v1/auth/phone/login", json={"phone": _PHONE, "code": login})
        assert opened.status_code == 200, opened.text

        refused = await _remove_phone(http, phone_code="123456")

    assert _refusal(refused) == (409, "last_sign_in_method")


async def test_a_provider_account_binds_a_number_only_on_a_fresh_sign_in(env, pool, provider):
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-fresh")
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_sessions SET created_at = NOW() - INTERVAL '1 hour' "
                "WHERE account_id = $1",
                created.json()["session"]["id"],
            )
        code = await _code(env, http, _PHONE, "bind", pool)
        stale = await http.post("/v1/auth/account/phone", json={"phone": _PHONE, "code": code})

        await _continue_with(http, provider, "gateway-fresh")
        bound = await http.post("/v1/auth/account/phone", json={"phone": _PHONE, "code": code})

    assert _refusal(stale) == (400, "proof_required")
    assert bound.status_code == 200, bound.text
    assert bound.json()["phone"] == _PHONE


async def test_without_a_password_a_code_to_the_number_confirms_unlinking(env, pool, provider):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-coded")
        code = await _code(env, http, _PHONE, "bind", pool)
        assert (
            await http.post("/v1/auth/account/phone", json={"phone": _PHONE, "code": code})
        ).status_code == 200

        unproven = await _unlink(http)
        # A code for another change does not confirm this one.
        removal = await _code(env, http, _PHONE, "remove_phone", pool)
        crossed = await _unlink(http, phone_code=removal)
        unlinking = await _code(env, http, _PHONE, "unlink_provider", pool)
        unlinked = await _unlink(http, phone_code=unlinking)
        last = await _remove_phone(http, phone_code=removal)

    assert _refusal(unproven) == (400, "proof_required")
    assert _refusal(crossed) == (400, "invalid_code")
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["provider_linked"] is False
    assert unlinked.json()["phone"] == _PHONE
    # Now the number is its only way in.
    assert _refusal(last) == (409, "last_sign_in_method")


async def test_without_a_password_a_code_to_the_number_confirms_its_removal(env, pool, provider):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-removes")
        code = await _code(env, http, _PHONE, "bind", pool)
        await http.post("/v1/auth/account/phone", json={"phone": _PHONE, "code": code})

        unproven = await _remove_phone(http)
        removal = await _code(env, http, _PHONE, "remove_phone", pool)
        removed = await _remove_phone(http, phone_code=removal)

    assert _refusal(unproven) == (400, "proof_required")
    assert removed.status_code == 200, removed.text
    assert removed.json()["phone"] is None
    assert removed.json()["provider_linked"] is True
