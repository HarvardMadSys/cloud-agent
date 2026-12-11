"""An account route refuses a spoiled text field with a 422 and writes nothing.

Over HTTP and real Postgres, with mail and texts in memory. Sign-up, sign-in,
recovery, phone codes, the waiting list and the account's own settings take a
person's text with no admitted session behind it. A NUL in a name or an
application failed the query that stored it with a 500, after the request
had already counted against its rate limits or spent its phone code, and a
password holding NUL was accepted. Now each text field holding NUL, or half a surrogate
pair, is refused before the route runs: not a row changes, and the same
request with the field clean then answers as it always did, its token or code
unspent.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import LOCAL_SECRET, PASSWORD, make_account, pool as pool

from cloud_agent.accounts import config, tokens
from cloud_agent.accounts.directory import LocalOwnerDirectory
from cloud_agent.api._parameters import NO_NUL_PATTERN
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import asyncpg
    from fastapi import FastAPI

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_EMAIL = "person@example.edu"
_PHONE = "+8613800138000"
#: Text a person may write: accented, a symbol, and an astral character the
#: client escapes as a surrogate pair.
_TEXT = "Trying the agent: naïve — ✓ 🚀"

#: What goes into a field, and the one error the answer then holds.
_SPOILERS: dict[str, tuple[str, dict[str, str]]] = {
    "nul": (
        "\x00",
        {
            "msg": f"String should match pattern '{NO_NUL_PATTERN}'",
            "type": "string_pattern_mismatch",
        },
    ),
    "surrogate": (
        "\ud800",
        {
            "msg": "Input should be a valid string, unable to parse raw data as a unicode string",
            "type": "string_unicode",
        },
    ),
}


class _Mailer:
    configured = True
    carries_codes = True

    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def send(self, mail: Any) -> bool:
        self.sent.append(mail)
        return True

    def token(self, kind: str) -> str:
        mail = next(mail for mail in reversed(self.sent) if mail.kind == kind)
        match = re.search(r"#token=([A-Za-z0-9_-]{43})$", mail.link)
        assert match, mail.link
        return match.group(1)


class _Texts:
    configured = True

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_code(self, phone: str, code: str) -> bool:
        self.sent.append((phone, code))
        return True


@pytest.fixture(scope="module")
def application() -> FastAPI:
    """One application for the module: its first request builds every route's handler."""
    from cloud_agent.app import create_app

    return create_app()


@pytest_asyncio.fixture
async def env(application, pool, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv(config.ENV_WEB_BASE_URL, "https://agents.example/agents")
    monkeypatch.setenv("AGENT_LOCAL_SMS_ENABLED", "true")
    config._derived.cache_clear()
    app = application
    storage = Storage(pool)
    app.state.storage = storage
    app.state.owners = LocalOwnerDirectory(storage.local_accounts)
    app.state.account_mailer = _Mailer()
    app.state.sms_sender = _Texts()
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="https://test",
        follow_redirects=False,
    ) as http:
        yield app, http


def _send(http: AsyncClient, method: str, path: str, body: dict[str, Any]) -> Any:
    """Send ``body`` as a browser's JSON encoder writes it, escapes and all."""
    return http.request(
        method,
        path,
        content=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )


async def _contents(pool: asyncpg.Pool) -> dict[str, str]:
    """A digest of every agent table's rows: any insert, update or delete changes one."""
    async with pool.acquire() as conn:
        names = [
            row["tablename"]
            for row in await conn.fetch(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename LIKE 'agent\\_%' ORDER BY tablename"
            )
        ]
        rows = await conn.fetch(
            " UNION ALL ".join(
                f"SELECT '{name}' AS name, "
                f"md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) AS digest "
                f"FROM {name} AS t"
                for name in names
            )
        )
    return {row["name"]: row["digest"] for row in rows}


# ── What a request needs first ───────────────────────────────────────────

_Made = dict[str, str]


async def _account(app: FastAPI, _pool: asyncpg.Pool, _http: AsyncClient, made: _Made) -> None:
    made["account"] = await make_account(app.state.storage, _EMAIL)


async def _unverified(app: FastAPI, _pool: asyncpg.Pool, _http: AsyncClient, made: _Made) -> None:
    accounts = app.state.storage.local_accounts
    made["account"] = await make_account(app.state.storage, _EMAIL, verified=False)
    made["verify"] = tokens.new_email_token()
    made["email_code"] = tokens.new_email_code()
    await accounts.issue_email_token(
        account_id=made["account"],
        purpose="verify_email",
        token_hash=tokens.email_token_hash(made["verify"]),
        ttl_s=600,
        code_hash=tokens.email_code_hash(made["account"], made["email_code"]),
    )


async def _reset_link(app: FastAPI, _pool: asyncpg.Pool, http: AsyncClient, made: _Made) -> None:
    asked = await http.post("/v1/auth/forgot-password", json={"email": _EMAIL})
    assert asked.status_code == 200, asked.text
    made["reset"] = app.state.account_mailer.token("reset_password")


async def _setup_code(app: FastAPI, _pool: asyncpg.Pool, _http: AsyncClient, made: _Made) -> None:
    made["setup"] = await app.state.storage.local_accounts.setup_code("AAAA-BBBB-CCCC")


async def _phone_code(app: FastAPI, http: AsyncClient, purpose: str) -> str:
    sent = await http.post("/v1/auth/phone/code", json={"phone": _PHONE, "purpose": purpose})
    assert sent.status_code == 200, sent.text
    number, code = app.state.sms_sender.sent[-1]
    assert number == _PHONE
    return code


async def _signup_code(app: FastAPI, _pool: asyncpg.Pool, http: AsyncClient, made: _Made) -> None:
    made["code"] = await _phone_code(app, http, "signup")


async def _phone_account(app: FastAPI, pool: asyncpg.Pool, http: AsyncClient, made: _Made) -> None:
    code = await _phone_code(app, http, "signup")
    created = await http.post(
        "/v1/auth/phone/signup", json={"phone": _PHONE, "code": code, "accepted_tos": True}
    )
    assert created.status_code == 201, created.text
    async with pool.acquire() as conn:
        # Past the wait between two codes to one number.
        await conn.execute(
            "UPDATE agent_local_phone_codes SET created_at = NOW() - INTERVAL '2 minutes'"
        )
    made["code"] = await _phone_code(app, http, "login")


async def _signed_in(_app: FastAPI, _pool: asyncpg.Pool, http: AsyncClient, _made: _Made) -> None:
    response = await http.post("/v1/auth/login", json={"identifier": _EMAIL, "password": PASSWORD})
    assert response.status_code == 200, response.text


async def _bind_code(app: FastAPI, _pool: asyncpg.Pool, http: AsyncClient, made: _Made) -> None:
    made["code"] = await _phone_code(app, http, "bind")


_STEPS: dict[str, Callable[[FastAPI, asyncpg.Pool, AsyncClient, _Made], Awaitable[None]]] = {
    "account": _account,
    "unverified": _unverified,
    "reset link": _reset_link,
    "setup code": _setup_code,
    "signup code": _signup_code,
    "phone account": _phone_account,
    "signed in": _signed_in,
    "bind code": _bind_code,
}

#: Each route: what it needs first, its clean body (``{name}`` is what a step
#: made), and what that body answered before this check existed.
_ROUTES = [
    pytest.param(
        (),
        "POST",
        "/v1/auth/signup",
        {
            "email": "new.person@example.edu",
            "password": PASSWORD,
            "user_name": "New Person",
            "use_case": _TEXT,
            "accepted_tos": True,
            "turnstile_token": "token-from-the-widget",
        },
        200,
        id="signup",
    ),
    pytest.param(
        ("account",),
        "POST",
        "/v1/auth/login",
        {"identifier": _EMAIL, "password": PASSWORD},
        200,
        id="login",
    ),
    pytest.param(
        ("unverified",),
        "POST",
        "/v1/auth/verify-email",
        {"token": "{verify}", "password": PASSWORD},
        200,
        id="verify",
    ),
    pytest.param(
        ("unverified",),
        "POST",
        "/v1/auth/verify-email/code",
        {"email": _EMAIL, "code": "{email_code}", "password": PASSWORD},
        200,
        id="verify-code",
    ),
    pytest.param(
        ("unverified",),
        "POST",
        "/v1/auth/resend-verification",
        {"email": _EMAIL},
        200,
        id="resend-verification",
    ),
    pytest.param(
        ("account",), "POST", "/v1/auth/forgot-password", {"email": _EMAIL}, 200, id="forgot"
    ),
    pytest.param(
        ("account", "reset link"),
        "POST",
        "/v1/auth/reset-password",
        {"token": "{reset}", "password": "Reset1Horse"},
        200,
        id="reset",
    ),
    pytest.param(
        ("setup code",),
        "POST",
        "/v1/auth/setup/admin",
        {
            "setup_code": "{setup}",
            "login_name": "root",
            "password": PASSWORD,
            "display_name": "Root Admin",
        },
        200,
        id="first-run-setup",
    ),
    pytest.param(
        (),
        "POST",
        "/v1/auth/phone/code",
        {"phone": _PHONE, "purpose": "signup", "turnstile_token": "token-from-the-widget"},
        200,
        id="phone-code",
    ),
    pytest.param(
        ("signup code",),
        "POST",
        "/v1/auth/phone/signup",
        {
            "phone": _PHONE,
            "code": "{code}",
            "user_name": "Phone Person",
            "use_case": _TEXT,
            "accepted_tos": True,
        },
        201,
        id="phone-signup",
    ),
    pytest.param(
        ("phone account",),
        "POST",
        "/v1/auth/phone/login",
        {"phone": _PHONE, "code": "{code}"},
        200,
        id="phone-login",
    ),
    pytest.param(
        ("account", "signed in"), "POST", "/v1/waitlist", {"purpose": _TEXT}, 200, id="waitlist"
    ),
    pytest.param(
        ("account", "signed in"),
        "PUT",
        "/v1/auth/account/locale",
        {"locale": "zh-CN", "chosen_at": "2026-12-01T00:00:00Z"},
        200,
        id="locale",
    ),
    pytest.param(
        ("account", "signed in"),
        "POST",
        "/v1/auth/account/password",
        {"old_password": PASSWORD, "new_password": "Changed1Horse"},
        200,
        id="change-password",
    ),
    pytest.param(
        ("account", "signed in"),
        "POST",
        "/v1/auth/account/email",
        {"email": "other.person@example.edu", "password": PASSWORD},
        200,
        id="bind-email",
    ),
    pytest.param(
        ("account", "signed in", "bind code"),
        "POST",
        "/v1/auth/account/phone",
        {"phone": _PHONE, "code": "{code}", "password": PASSWORD},
        200,
        id="bind-phone",
    ),
    pytest.param(
        ("account", "signed in"),
        "POST",
        "/v1/auth/account/delete",
        {"confirm": _EMAIL, "password": PASSWORD},
        200,
        id="delete-account",
    ),
    pytest.param(
        ("account", "signed in"),
        "POST",
        "/v1/auth/switch",
        {"account_id": "{account}"},
        200,
        id="switch",
    ),
]


@pytest.mark.parametrize(("needs", "method", "path", "body", "status"), _ROUTES)
async def test_a_spoiled_field_is_refused_and_writes_nothing(
    env: tuple[FastAPI, AsyncClient],
    pool: asyncpg.Pool,
    needs: tuple[str, ...],
    method: str,
    path: str,
    body: dict[str, Any],
    status: int,
):
    app, http = env
    made: _Made = {}
    for step in needs:
        await _STEPS[step](app, pool, http, made)
    clean = {
        field: value.format(**made) if isinstance(value, str) else value
        for field, value in body.items()
    }

    before = await _contents(pool)
    answered: list[tuple[str, str, int]] = []
    for field, value in clean.items():
        if not isinstance(value, str):
            continue
        for spoiler, (character, error) in _SPOILERS.items():
            spoiled = {**clean, field: value[:2] + character + value[2:]}
            response = await _send(http, method, path, spoiled)
            if response.status_code != 422 or response.json() != {
                "detail": [{"loc": ["body", field], **error}]
            }:
                answered.append((field, spoiler, response.status_code))
    after = await _contents(pool)
    written = sorted(name for name, digest in after.items() if before[name] != digest)

    assert (answered, written) == ([], [])
    # Nothing was counted or spent: the same request, clean, answers as it did.
    answer = await _send(http, method, path, clean)
    assert answer.status_code == status, answer.text


async def test_text_a_person_writes_is_kept_as_written(
    env: tuple[FastAPI, AsyncClient], pool: asyncpg.Pool
):
    """Only half a surrogate pair is refused; a whole one is the character it encodes."""
    app, http = env
    made: _Made = {}
    for step in ("account", "signed in"):
        await _STEPS[step](app, pool, http, made)

    applied = await _send(http, "POST", "/v1/waitlist", {"purpose": _TEXT})

    assert applied.status_code == 200, applied.text
    assert applied.json()["purpose"] == _TEXT
    record = await app.state.storage.local_accounts.get_account(made["account"])
    assert record is not None and record.purpose == _TEXT
