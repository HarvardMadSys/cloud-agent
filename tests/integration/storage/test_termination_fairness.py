"""One hung host never keeps the enforcement pass from the other ended accounts."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import suppress
from typing import Any

import pytest
from tests.support.host_calls import TERMINAL_LIMITS, AnswersCalls, Asked, answers, member_state
from tests.support.local_accounts import LOCAL_SECRET, act, make_account

from cloud_agent.accounts import config
from cloud_agent.application import detached_work, residency
from cloud_agent.application.accounts import owner_termination
from cloud_agent.application.accounts.owner_termination import (
    enforce_ended_access,
    terminate_owner_access,
)
from cloud_agent_shared.contract.manager_members import RESIDENCY_LOST
from cloud_agent_shared.contract.manager_terminals import (
    LIST_TERMINALS,
    RESUME_TERMINALS,
    SUSPEND_TERMINALS,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _Manager(AnswersCalls):
    """One host's sandbox manager; a hung one accepts a request and never answers."""

    def __init__(self, host: str, hosts: _Hosts) -> None:
        self.hung = host.startswith("hung")
        self.hosts = hosts

    async def _answer(self) -> None:
        if self.hung:
            await self.hosts.hang()

    @answers(RESIDENCY_LOST)
    async def close_residency(self, _asked: Asked) -> dict[str, Any]:
        await self._answer()
        return member_state()

    @answers(SUSPEND_TERMINALS)
    async def suspend_terminals(self, _asked: Asked) -> dict[str, Any]:
        await self._answer()
        return {"ok": True, "suspended": 0}

    @answers(LIST_TERMINALS)
    async def list_terminals(self, _asked: Asked) -> dict[str, Any]:
        return {"terminals": [], **TERMINAL_LIMITS}

    @answers(RESUME_TERMINALS)
    async def resume_terminals(self, asked: Asked) -> dict[str, Any]:
        self.hosts.cleaned.append(asked.workspace_id)
        return {"ok": True, "resumed": 0}


class _Hosts:
    """Which hosts hold each account's sandbox groups, and the groups cleaned up."""

    def __init__(self) -> None:
        self.groups: dict[str, list[str]] = {}
        self.residencies: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.cleaned: list[str] = []

    async def hang(self) -> None:
        await asyncio.Event().wait()

    async def end_owner_work(self, user_id: str) -> dict[str, Any]:
        return {
            "running": 0,
            "released_residencies": self.residencies.pop(user_id, []),
            "groups": [
                {
                    "sandbox_id": f"{user_id}@{host}",
                    "workspace_id": f"{user_id}@{host}",
                    "host": host,
                }
                for host in self.groups[user_id]
            ],
        }


@pytest.fixture
def hosts(storage, monkeypatch) -> _Hosts:
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    fake = _Hosts()

    async def get_host(*, host: str) -> dict[str, str]:
        return {"host": host, "status": "online"}

    monkeypatch.setattr(storage.owner_work, "end_owner_work", fake.end_owner_work)
    monkeypatch.setattr(storage.host_pool, "get_host", get_host)
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
        lambda row: _Manager(row["host"], fake),
    )
    return fake


async def _revoked(storage, hosts: _Hosts, name: str, *on: str) -> tuple[str, int]:
    account_id = await make_account(storage, f"{name}@example.org", admission="approved")
    hosts.groups[account_id] = list(on)
    return account_id, (await act(storage, account_id, "revoke")).account.version


async def _pass(storage, deadline: float) -> None:
    """One enforcement pass under the worker's kind of deadline."""
    with suppress(TimeoutError):
        async with asyncio.timeout(deadline):
            await enforce_ended_access(storage)


def _host_timeout(monkeypatch, seconds: float) -> None:
    monkeypatch.setattr(owner_termination, "HOST_TIMEOUT_S", seconds)
    monkeypatch.setattr(residency, "RELEASED_RESIDENCY_CLOSE_TIMEOUT_S", seconds)


def _hung_hosts_alone_take_time(hosts: _Hosts, monkeypatch) -> None:
    """Let a second pass on the loop's clock, and none for real, each time a hung host is awaited.

    The limits of a pass can then be so long that what the database takes for real is nothing.
    """
    loop = asyncio.get_running_loop()
    real_time, waited = loop.time, 0.0

    async def hang() -> None:
        nonlocal waited
        while True:
            waited += 1
            await asyncio.sleep(0)

    monkeypatch.setattr(loop, "time", lambda: real_time() + waited)
    monkeypatch.setattr(hosts, "hang", hang)


async def test_a_hung_host_holds_up_only_its_own_account(storage, hosts, monkeypatch):
    _host_timeout(monkeypatch, 0.2)
    hung = await _revoked(storage, hosts, "hung", "hung-host")
    later, _generation = await _revoked(storage, hosts, "later", "healthy")
    await _pass(storage, 5)
    assert hosts.cleaned == [f"{later}@healthy"]
    # The unacknowledged one stays open, so it still blocks approval and is retried.
    assert await storage.local_accounts.open_terminations(limit=10) == [hung]


async def test_an_attempt_the_pass_deadline_cut_off_goes_last_next_time(storage, hosts):
    """With the default host timeout, so only the order can let the later account in."""
    hung = await _revoked(storage, hosts, "hung", "hung-host")
    later = await _revoked(storage, hosts, "later", "healthy")
    assert await storage.local_accounts.open_terminations(limit=10) == [hung, later]
    await _pass(storage, 3)
    assert await storage.local_accounts.open_terminations(limit=10) == [later, hung]
    await _pass(storage, 3)
    assert hosts.cleaned == [f"{later[0]}@healthy"]


async def test_the_residual_sweep_does_not_wait_for_the_open_records(storage, hosts, monkeypatch):
    await _revoked(storage, hosts, "hung", "hung-host")
    hosts.groups["residual"] = ["healthy"]

    async def ended(*, limit: int) -> list[str]:
        return ["residual"]

    monkeypatch.setattr(storage.local_accounts, "accounts_with_ended_access", ended)
    await _pass(storage, 3)
    assert hosts.cleaned == ["residual@healthy"]


async def test_a_hung_host_does_not_hold_up_the_accounts_other_hosts(storage, hosts, monkeypatch):
    """The first attempt runs without the pass's deadline, so it must end by itself."""
    _host_timeout(monkeypatch, 0.2)
    account_id, generation = await _revoked(storage, hosts, "both", "hung-host", "healthy")
    hosts.residencies[account_id] = [
        {"thread_id": "thread", "generation": 1, "host": "hung-host"},
    ]
    async with asyncio.timeout(5):
        assert await terminate_owner_access(storage, account_id, generation) is False
    assert hosts.cleaned == [f"{account_id}@healthy"]
    assert await storage.local_accounts.open_terminations(limit=10) == [(account_id, generation)]


async def test_hosts_that_stay_away_use_up_no_pass(storage, hosts, monkeypatch):
    """Each pass ends by itself, so it counts as a success, and leaves nobody out for good."""
    monkeypatch.setattr(owner_termination, "ACCOUNTS_START_FOR_S", 30)
    monkeypatch.setattr(owner_termination, "ACCOUNT_DEADLINE_S", 20)
    _host_timeout(monkeypatch, 1000)
    _hung_hosts_alone_take_time(hosts, monkeypatch)
    hung = [await _revoked(storage, hosts, f"hung-{n}", "hung-host") for n in range(5)]
    later, _generation = await _revoked(storage, hosts, "later", "healthy")
    for _ in range(3):
        async with asyncio.timeout(owner_termination.ENFORCEMENT_DEADLINE_S):
            await enforce_ended_access(storage)
    assert hosts.cleaned == [f"{later}@healthy"]
    assert sorted(await storage.local_accounts.open_terminations(limit=10)) == sorted(hung)


async def _age(pool, account_id: str, *, opened: str, tried: str | None = None) -> None:
    """Let the record have been opened, and last tried, this long ago."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_access_terminations SET created_at = NOW() - $2::text::interval, "
            "last_attempt_at = NOW() - $3::text::interval WHERE account_id = $1",
            account_id,
            opened,
            tried,
        )


async def test_a_cleanup_that_stays_open_is_reported_until_that_is_delivered(
    pool, storage, hosts, monkeypatch
):
    """A host that never answers must not leave the record open with nobody told."""
    _host_timeout(monkeypatch, 0.01)
    told: list[tuple[str, dict[str, str]]] = []
    away = True

    async def deliver(event: str, details: dict[str, str]) -> None:
        told.append((event, details))
        if away:
            raise OSError("the webhook is away")

    monkeypatch.setattr("cloud_agent.application.accounts.owner_termination.deliver_event", deliver)
    account_id, _generation = await _revoked(storage, hosts, "hung", "hung-host")

    async def told_by_a_pass(opened: str) -> int:
        await _age(pool, account_id, opened=opened)
        told.clear()
        assert await enforce_ended_access(storage) == 1
        await detached_work.finish_detached_work(5)
        return len(told)

    assert await told_by_a_pass("5 minutes") == 0
    assert await told_by_a_pass("12 minutes") == 1
    assert told[0] == (
        "account_access_cleanup_stalled",
        {"account": account_id, "open_minutes": "12", "last_outcome": "terminals_pending"},
    )
    # The delivery failed, so the next attempt sends it; and once it arrived, none does for a day.
    assert await told_by_a_pass("13 minutes") == 1
    away = False
    assert await told_by_a_pass("14 minutes") == 1
    assert await told_by_a_pass("15 minutes") == 0
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_access_terminations SET reported_at = NOW() - INTERVAL '25 hours'"
        )
    assert await told_by_a_pass("26 hours") == 1

    # Closed and opened again, it is a new cleanup: ten minutes later the operator is told again.
    hosts.groups[account_id] = ["healthy"]
    await _age(pool, account_id, opened="26 hours")
    await enforce_ended_access(storage)
    assert await storage.local_accounts.open_terminations(limit=10) == []
    hosts.groups[account_id] = ["hung-host"]
    assert await storage.local_accounts.reopen_termination(account_id)
    told.clear()
    await enforce_ended_access(storage)
    await detached_work.finish_detached_work(5)
    assert told == []
    assert await told_by_a_pass("11 minutes") == 1


async def test_a_cleanup_that_stays_open_is_tried_less_and_less_often(pool, storage, hosts):
    account_id, generation = await _revoked(storage, hosts, "hung", "hung-host")
    record = [(account_id, generation)]
    accounts = storage.local_accounts
    for opened, tried, due in (
        ("5 minutes", "1 second", record),
        ("1 hour", "4 minutes", []),
        ("1 hour", "7 minutes", record),
        ("3 days", "9 minutes", []),
        ("3 days", "11 minutes", record),
        ("3 days", None, record),
    ):
        await _age(pool, account_id, opened=opened, tried=tried)
        assert await accounts.open_terminations(limit=10) == due, (opened, tried)
    # New work to end does not wait for the next attempt.
    await _age(pool, account_id, opened="3 days", tried="1 minute")
    assert await accounts.reopen_termination(account_id)
    assert await accounts.open_terminations(limit=10) == record
