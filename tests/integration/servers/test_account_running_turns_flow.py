"""An administrator sets one account's cap on running turns and its notes, over HTTP."""

from __future__ import annotations

import json
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import (
    LOCAL_SECRET,
    PASSWORD,
    make_account,
)
from tests.support.services import use_services
from tests.support.storage import partial_storage

from cloud_agent.accounts import config
from cloud_agent.application import running_turn_exceptions
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ADMIN_TOKEN = "admin-token-for-tests-0123456789abcdef"
_ADMIN = {"authorization": f"Bearer {_ADMIN_TOKEN}"}


@pytest_asyncio.fixture
async def env(pool, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv(config.ENV_WEB_BASE_URL, "https://agents.example/agents")
    monkeypatch.setenv("ADMIN_TOKEN", _ADMIN_TOKEN)
    config._derived.cache_clear()
    from cloud_agent.app import create_app

    app = create_app()
    use_services(
        app,
        storage=Storage(pool),
    )
    yield app
    running_turn_exceptions.forget_running_turn_exceptions()


def _client(app: Any) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app, client=("203.0.113.9", 40001)), base_url="https://test"
    )


async def test_default_no_limit_and_a_number_are_told_apart(env):
    accounts = env.state.services.storage.local_accounts
    account = await make_account(
        env.state.services.storage, "owner@example.edu", admission="approved"
    )
    await running_turn_exceptions.refresh_running_turn_exceptions(
        partial_storage(local_accounts=accounts)
    )
    assert running_turn_exceptions.running_turn_exceptions_may_exist() is False
    path = f"/v1/admin/accounts/{account}"

    async with _client(env) as http:
        read = (await http.get(path, headers=_ADMIN)).json()
        assert read["running_turns"] == {"mode": "default", "limit": None, "default_limit": 4}
        version = read["waitlist"]["version"]
        for body, stored in (
            ({"mode": "limited", "limit": 3}, 3),
            ({"mode": "unlimited"}, 0),
            ({"mode": "default"}, None),
        ):
            answer = await http.patch(
                f"{path}/running-turns", json={**body, "expected_version": version}, headers=_ADMIN
            )
            assert answer.status_code == 200, answer.text
            version = answer.json()["waitlist"]["version"]
            shown = {"limit": None, "default_limit": 4, **body}
            assert answer.json()["running_turns"] == shown
            assert (await http.get(path, headers=_ADMIN)).json()["running_turns"] == shown
            assert (await accounts.get_account(account)).max_running_turns == stored
            # The process that saved it looks for exceptions from the next claim on.
            assert running_turn_exceptions.running_turn_exceptions_may_exist() is True

        stale = await http.patch(
            f"{path}/running-turns",
            json={"mode": "unlimited", "expected_version": 1},
            headers=_ADMIN,
        )
        assert stale.status_code == 409

    await running_turn_exceptions.refresh_running_turn_exceptions(
        partial_storage(local_accounts=accounts)
    )
    assert running_turn_exceptions.running_turn_exceptions_may_exist() is False


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "limited"},
        {"mode": "limited", "limit": 0},
        {"mode": "limited", "limit": -1},
        {"mode": "limited", "limit": 10_001},
        {"mode": "default", "limit": 3},
        {"mode": "unlimited", "limit": 3},
        {"limit": 3},
        {"mode": "none"},
        {"mode": "default", "cap": 3},
    ],
    ids=json.dumps,
)
async def test_an_ambiguous_cap_is_refused(env, body):
    account = await make_account(
        env.state.services.storage, "owner@example.edu", admission="approved"
    )
    async with _client(env) as http:
        answer = await http.patch(
            f"/v1/admin/accounts/{account}/running-turns",
            json={**body, "expected_version": 1},
            headers=_ADMIN,
        )
    assert answer.status_code == 422


async def _audited(pool: Any, account: str) -> list[tuple[str, dict[str, Any], str | None]]:
    rows = await pool.fetch(
        "SELECT action, details, reason FROM agent_admin_audit_log "
        "WHERE target_user_id = $1 ORDER BY id",
        account,
    )
    return [(row["action"], json.loads(row["details"]), row["reason"]) for row in rows]


_SET: dict[str, Any] = {
    "admin_note": "Known collaborator",
    "suspension_message": "Contact the lab office.",
    "running_turns": {"mode": "limited", "limit": 3},
}


async def _all_set(http: AsyncClient, path: str) -> dict[str, Any]:
    version = (await http.get(path, headers=_ADMIN)).json()["waitlist"]["version"]
    answer = await http.patch(
        f"{path}/values", json={**_SET, "expected_version": version}, headers=_ADMIN
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_the_limit_and_the_notes_are_saved_together_and_what_is_left_out_stays(env, pool):
    account = await make_account(
        env.state.services.storage, "owner@example.edu", admission="approved"
    )
    path = f"/v1/admin/accounts/{account}"
    before = len(await _audited(pool, account))
    await running_turn_exceptions.refresh_running_turn_exceptions(env.state.services.storage)
    assert running_turn_exceptions.running_turn_exceptions_may_exist() is False

    async with _client(env) as http:
        version = (await http.get(path, headers=_ADMIN)).json()["waitlist"]["version"]

        async def save(**values: Any) -> dict[str, Any]:
            nonlocal version
            answer = await http.patch(
                f"{path}/values", json={**values, "expected_version": version}, headers=_ADMIN
            )
            assert answer.status_code == 200, answer.text
            # One change of the account, whatever is in it.
            assert answer.json()["waitlist"]["version"] == version + 1
            version += 1
            assert (await http.get(path, headers=_ADMIN)).json()["admin_note"] == (
                answer.json()["admin_note"]
            )
            return answer.json()

        saved = await save(
            admin_note=" Known collaborator ",
            suspension_message="Contact the lab office.",
            running_turns={"mode": "limited", "limit": 3},
            note="Asked for by the lab",
        )
        assert saved["admin_note"] == "Known collaborator"
        assert saved["suspension_message"] == "Contact the lab office."
        assert saved["running_turns"] == {"mode": "limited", "limit": 3, "default_limit": 4}
        assert running_turn_exceptions.running_turn_exceptions_may_exist() is True

        saved = await save(admin_note="")
        assert saved["admin_note"] is None
        assert saved["suspension_message"] == "Contact the lab office."
        assert saved["running_turns"]["limit"] == 3

        saved = await save(running_turns={"mode": "default"})
        assert saved["running_turns"] == {"mode": "default", "limit": None, "default_limit": 4}
        assert saved["suspension_message"] == "Contact the lab office."

    why = "Asked for by the lab"
    assert (await _audited(pool, account))[before:] == [
        (
            "agent.local_account.annotate",
            {"fields": ["admin_note", "suspension_message"], "version": version - 2},
            why,
        ),
        (
            "agent.local_account.set_running_turns",
            {
                "from": {"running_turns": "default"},
                "to": {"running_turns": 3},
                "version": version - 2,
            },
            why,
        ),
        (
            "agent.local_account.annotate",
            {"fields": ["admin_note"], "version": version - 1},
            None,
        ),
        (
            "agent.local_account.set_running_turns",
            {
                "from": {"running_turns": 3},
                "to": {"running_turns": "default"},
                "version": version,
            },
            None,
        ),
    ]


@pytest.mark.parametrize(
    ("values", "status"),
    [
        (
            {"admin_note": "New", "running_turns": {"mode": "unlimited"}, "expected_version": 99},
            409,
        ),
        ({"admin_note": "New", "running_turns": {"mode": "limited"}}, 422),
        ({"admin_note": "New", "running_turns": {"mode": "limited", "limit": 0}}, 422),
        ({"admin_note": "New", "limit": 3}, 422),
        ({"admin_note": "New", "note": "x" * 301}, 422),
        ({"admin_note": "x" * 2001, "running_turns": {"mode": "unlimited"}}, 422),
        ({"note": "Nothing"}, 422),
        ({}, 422),
    ],
)
async def test_nothing_is_saved_of_values_that_are_refused(env, pool, values, status):
    account = await make_account(
        env.state.services.storage, "owner@example.edu", admission="approved"
    )
    path = f"/v1/admin/accounts/{account}"
    before = await _audited(pool, account)
    async with _client(env) as http:
        read = (await http.get(path, headers=_ADMIN)).json()
        answer = await http.patch(
            f"{path}/values",
            json={"expected_version": read["waitlist"]["version"], **values},
            headers=_ADMIN,
        )
        assert answer.status_code == status, answer.text
        assert (await http.get(path, headers=_ADMIN)).json() == read
    assert await _audited(pool, account) == before


@pytest.mark.parametrize(
    ("cleared", "field", "default"),
    [
        ({"admin_note": None}, "admin_note", None),
        ({"admin_note": " "}, "admin_note", None),
        ({"suspension_message": None}, "suspension_message", None),
        ({"suspension_message": ""}, "suspension_message", None),
        (
            {"running_turns": None},
            "running_turns",
            {"mode": "default", "limit": None, "default_limit": 4},
        ),
    ],
)
async def test_null_or_an_empty_text_clears_a_value_and_no_other(
    env, pool, cleared, field, default
):
    account = await make_account(
        env.state.services.storage, "owner@example.edu", admission="approved"
    )
    path = f"/v1/admin/accounts/{account}"
    async with _client(env) as http:
        before = await _all_set(http, path)
        version = before["waitlist"]["version"]
        assert before[field] != default
        answer = await http.patch(
            f"{path}/values", json={**cleared, "expected_version": version}, headers=_ADMIN
        )
        assert answer.status_code == 200, answer.text
    after = answer.json()
    assert after[field] == default
    values = {"admin_note", "suspension_message", "running_turns"}
    assert {name: after[name] for name in values - {field}} == {
        name: before[name] for name in values - {field}
    }


@pytest.mark.parametrize(
    ("route", "body"),
    [
        ("values", {**_SET, "note": "Once more"}),
        ("notes", {name: _SET[name] for name in ("admin_note", "suspension_message")}),
        ("running-turns", _SET["running_turns"]),
    ],
)
async def test_what_is_as_it_was_is_neither_saved_nor_recorded(env, pool, route, body):
    account = await make_account(
        env.state.services.storage, "owner@example.edu", admission="approved"
    )
    path = f"/v1/admin/accounts/{account}"
    async with _client(env) as http:
        saved = await _all_set(http, path)
        version = saved["waitlist"]["version"]
        before = await _audited(pool, account)
        stale = await http.patch(
            f"{path}/{route}", json={**body, "expected_version": version - 1}, headers=_ADMIN
        )
        assert stale.status_code == 409
        again = await http.patch(
            f"{path}/{route}", json={**body, "expected_version": version}, headers=_ADMIN
        )
        assert (again.status_code, again.json()) == (200, saved)
        assert await _audited(pool, account) == before

        # Beside a value that differs, only that one is recorded.
        answer = await http.patch(
            f"{path}/values",
            json={**_SET, "suspension_message": "Closed", "expected_version": version},
            headers=_ADMIN,
        )
        assert answer.status_code == 200, answer.text
    assert (await _audited(pool, account))[len(before) :] == [
        (
            "agent.local_account.annotate",
            {"fields": ["suspension_message"], "version": version + 1},
            None,
        )
    ]


@pytest.mark.parametrize(
    ("route", "needed"),
    [
        ("values", "Give running_turns, admin_note or suspension_message."),
        ("notes", "Give admin_note or suspension_message."),
    ],
)
async def test_a_request_without_a_value_says_what_it_takes(env, route, needed):
    account = await make_account(
        env.state.services.storage, "owner@example.edu", admission="approved"
    )
    async with _client(env) as http:
        answer = await http.patch(
            f"/v1/admin/accounts/{account}/{route}", json={"expected_version": 1}, headers=_ADMIN
        )
    assert answer.status_code == 422
    assert answer.json()["detail"]["error"] == {"type": "nothing_to_change", "message": needed}


@pytest.mark.parametrize(
    ("route", "body"),
    [
        ("running-turns", {"mode": "unlimited"}),
        ("values", {"running_turns": {"mode": "unlimited"}, "admin_note": "Known"}),
    ],
)
async def test_only_an_administrator_sets_values(env, pool, route, body):
    storage = env.state.services.storage
    owner = await make_account(storage, "owner@example.edu", admission="approved")
    admin = await make_account(storage, "admin@example.edu", admission="approved", admin=True)
    path = f"/v1/admin/accounts/{owner}/{route}"

    async def attempt(http: AsyncClient) -> Any:
        record = await storage.local_accounts.get_account(owner)
        return await http.patch(path, json={**body, "expected_version": record.version})

    async def signed_in(http: AsyncClient, email: str) -> None:
        answer = await http.post("/v1/auth/login", json={"identifier": email, "password": PASSWORD})
        assert answer.status_code == 200, answer.text

    async with _client(env) as http:
        assert (await attempt(http)).status_code in (401, 403)
    async with _client(env) as http:
        await signed_in(http, "owner@example.edu")
        assert (await attempt(http)).status_code == 403
    untouched = await storage.local_accounts.get_account(owner)
    assert (untouched.max_running_turns, untouched.admin_note) == (None, None)

    async with _client(env) as http:
        await signed_in(http, "admin@example.edu")
        changed = await attempt(http)
        assert changed.status_code == 200, changed.text
    row = await pool.fetchrow(
        "SELECT actor_id, details FROM agent_admin_audit_log "
        "WHERE action = 'agent.local_account.set_running_turns' AND target_user_id = $1",
        owner,
    )
    assert row["actor_id"] == f"admin:{admin}"
    assert json.loads(row["details"])["to"] == {"running_turns": "no limit"}
