"""A phone number and the provider link are ways into an account: only its owner adds or removes one.

Over HTTP and real Postgres, with texts in memory and the identity provider
played as in ``test_provider_sign_in_flow``. A session proves a session, not a
person, so each change is confirmed: with the password, a code sent to the
account's own number, or a recent sign-in with the provider.
"""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.integration.servers.test_local_account_parity_flow import _Mailer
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
    act,
    finish_termination,
    make_account,
)
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.accounts import config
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
    use_services(app, storage=storage, sms_sender=lambda texts=_Texts(): texts)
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
    return app.state.services.sms_sender().code_for(phone)


def _refusal(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]["error"]["type"]


async def _remove_phone(http, **proof: str) -> Any:
    return await http.request("DELETE", "/v1/auth/account/phone", json=proof)


async def _unlink(http, **proof: str) -> Any:
    return await http.request("DELETE", "/v1/auth/account/provider", json=proof)


async def _signed_in(app, http, email: str) -> str:
    account_id = await make_account(app.state.services.storage, email)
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


async def _phone_added(app, http, pool, **proof: str) -> None:
    code = await _code(app, http, _PHONE, "bind", pool)
    added = await http.post("/v1/auth/account/phone", json={"phone": _PHONE, "code": code, **proof})
    assert added.status_code == 200, added.text


@pytest.mark.parametrize("ending", ["revoke", "reject", "reapplied"])
async def test_an_account_not_accepted_keeps_its_ways_in(env, pool, provider, ending):
    """Freed, the provider account or the number could open a new account, approved at once."""
    storage = env.state.services.storage
    async with _browser(env) as http:
        account_id = await _signed_in(env, http, "dee@example.org")
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        code, state = provider.authorize(started.json()["authorization_url"], "gateway-ended")
        linked = await http.post("/v1/auth/provider/finish", json={"code": code, "state": state})
        assert linked.json() == {"outcome": "linked"}
        await _phone_added(env, http, pool, password=PASSWORD)
        if ending == "revoke":
            await act(storage, account_id, "approve")
            await act(storage, account_id, "revoke")
            await finish_termination(storage, account_id)
        else:
            await storage.local_accounts.submit_application(account_id=account_id, purpose="p")
            await act(storage, account_id, "reject")
        if ending == "reapplied":
            await storage.local_accounts.submit_application(account_id=account_id, purpose="p")
        await http.post(
            "/v1/auth/login", json={"identifier": "dee@example.org", "password": PASSWORD}
        )

        # Refused before the owner is asked to confirm, and again under the account's lock.
        assert _refusal(await _unlink(http)) == (409, "sign_in_method_kept")
        assert _refusal(await _remove_phone(http)) == (409, "sign_in_method_kept")
        accounts = storage.local_accounts
        change = {"account_id": account_id, "keep_session_id": None}
        assert await accounts.unlink_provider(**change) == "not_accepted"
        assert await accounts.remove_phone(**change) == "not_accepted"

        await act(storage, account_id, "approve")
        await http.post(
            "/v1/auth/login", json={"identifier": "dee@example.org", "password": PASSWORD}
        )
        assert (await _unlink(http, password=PASSWORD)).status_code == 200
        assert (await _remove_phone(http, password=PASSWORD)).status_code == 200


@pytest.mark.parametrize(
    ("issuer", "advice"),
    [("", "a password first"), ("https://new.example", "or link another service, first")],
)
async def test_a_link_this_deployment_no_longer_offers_is_no_way_in(
    env, pool, provider, issuer, advice
):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-moved")
        await _phone_added(env, http, pool)
        _configure(**{"accounts.sms_enabled": True, "sign_in_provider.issuer": issuer})
        refused = await _remove_phone(http, phone_code="123456")
    assert _refusal(refused) == (409, "last_sign_in_method")
    assert advice in refused.json()["detail"]["error"]["message"]


async def test_a_number_is_no_way_in_while_phone_sign_in_is_off(env, pool, provider):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-no-texts")
        await _phone_added(env, http, pool)
        _configure(**{"accounts.sms_enabled": False})
        refused = await _unlink(http, phone_code="123456")
    assert _refusal(refused) == (409, "last_sign_in_method")
    assert "phone" not in refused.json()["detail"]["error"]["message"]


async def test_asking_for_a_new_email_counts_against_the_mail_limits(env, provider):
    """An account with no password to count has only these between it and any mailbox."""
    services, mailer = env.state.services, _Mailer()
    use_services(
        env, storage=services.storage, sms_sender=services.sms_sender, account_mailer=mailer
    )
    await make_account(services.storage, "taken@example.edu")
    # A public address: a loopback one shares the wider window of every proxy.
    transport = ASGITransport(app=env, client=("198.51.100.7", 40001))
    async with AsyncClient(transport=transport, base_url="https://test") as http:
        await _continue_with(http, provider, "gateway-mails")

        async def ask(email: str) -> int:
            return (await http.post("/v1/auth/account/email", json={"email": email})).status_code

        assert [await ask("same@example.edu") for _ in range(4)] == [200, 200, 200, 429]
        assert await ask("taken@example.edu") == 409
        # Ten an hour from one address, whatever mailboxes they name.
        assert [await ask(f"other{n}@example.edu") for n in range(6)] == [200] * 5 + [429]
        assert await ask("taken@example.edu") == 429
    assert sum(mail.to == "same@example.edu" for mail in mailer.sent) == 3
