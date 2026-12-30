"""Revoking a local account stops its work: real Postgres, real claims and residencies.

The owner is an account, its directory is the real one over the store, and
every turn runs on the owner's own verified model connection, as a local
account's turns must. Each case drives the real worker and residency paths: a
revocation must stop queued and running turns, release residencies (and the
connection key's binding to them), refuse a residency an attempt admitted
before it tries to establish afterwards, hold the waiting queue, kill the
group's terminals, and keep re-approval waiting until all of that is
acknowledged — without a later retry touching work the new approval allows.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import tests.integration.servers.test_pending_message_queue as queue
from fastapi import HTTPException
from tests.integration.servers.test_fork_source_release import _fork
from tests.integration.servers.test_pending_message_queue import (
    _claim_body,
    api as api,
)
from tests.support.host_calls import (
    TERMINAL_LIMITS,
    AnswersCalls,
    Asked,
    answers,
    member_state,
    terminal,
)
from tests.support.local_accounts import LOCAL_SECRET, act, make_account
from tests.support.model_connections import (
    TEST_API_KEY,
    use_test_cipher,
    verified_connection,
)

from cloud_agent.accounts import config
from cloud_agent.accounts.directory import (
    LocalOwnerDirectory,
)
from cloud_agent.api._local_auth import terminal_open_fence
from cloud_agent.api.deps import get_owner_directory
from cloud_agent.application.accounts.owner_termination import (
    enforce_ended_access,
    terminate_owner_access,
)
from cloud_agent.application.models.model_connections import connection_residency_credential
from cloud_agent.application.residency import close_due_residencies
from cloud_agent.domain.accounts import AccountTransitionRefused, permissions_for
from cloud_agent.domain.execution import CANCELLED
from cloud_agent.domain.model_connections import ModelConnectionUnusable
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.storage.repositories import session_fork
from cloud_agent_shared.contract.manager_members import RESIDENCY_LOST
from cloud_agent_shared.contract.manager_sessions import STOP_TURN
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    LIST_TERMINALS,
    RESUME_TERMINALS,
    SUSPEND_TERMINALS,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

OWNER = "01J0000000000000000000WNER"
MODEL = "provider-model"
#: The product's own lookup, which the fixture replaces.
ROUTE = sandbox_manager_routing.sandbox_manager_for_host


class _Manager(AnswersCalls):
    """A sandbox manager that records what termination asks of it."""

    def __init__(self, *, fail_suspend: bool = False) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.fail_suspend = fail_suspend
        self.fail_delete = False
        #: The terminals the host is running; a kill removes one.
        self.terminals = ["term-1", "term-2"]
        #: Set to hold a pass inside its first host call until released.
        self.hold: asyncio.Event | None = None
        self.entered = asyncio.Event()

    @answers(RESIDENCY_LOST)
    async def close_residency(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("residency_lost", asked.path["thread_id"]))
        return member_state()

    @answers(STOP_TURN)
    async def stop_turn(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("stop", asked.path["thread_id"], asked.request.owner))
        return {"interrupted": True}

    @answers(SUSPEND_TERMINALS)
    async def suspend_terminals(self, asked: Asked) -> dict[str, Any]:
        if self.fail_suspend:
            raise ConnectionError("host away")
        self.calls.append(("suspend", asked.workspace_id, asked.request.job_id))
        self.entered.set()
        if self.hold is not None:
            await self.hold.wait()
        return {"ok": True, "suspended": len(self.terminals)}

    @answers(LIST_TERMINALS)
    async def list_terminals(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("list", asked.workspace_id))
        return {"terminals": [terminal(id=name) for name in self.terminals], **TERMINAL_LIMITS}

    @answers(CLOSE_TERMINAL)
    async def delete_terminal(self, asked: Asked) -> dict[str, Any]:
        terminal_id = asked.path["terminal_id"]
        if self.fail_delete:
            raise ConnectionError("host away")
        self.calls.append(("delete", terminal_id))
        if terminal_id in self.terminals:
            self.terminals.remove(terminal_id)
        return terminal(id=terminal_id, state="closed")

    @answers(RESUME_TERMINALS)
    async def resume_terminals(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("resume", asked.workspace_id, asked.request.job_id))
        return {"ok": True, "resumed": 0}


@pytest_asyncio.fixture(autouse=True)
async def _local_owner(api, monkeypatch):
    """Make the queue fixture's owner a local account whose turns run on its own connection."""
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "true")
    use_test_cipher(monkeypatch)
    # The fixture's owner override reads this name on every request.
    monkeypatch.setattr(queue, "_OWNER", OWNER)
    await make_account(api.store, "owner@example.org", admission="approved", account_id=OWNER)
    owners = LocalOwnerDirectory(api.store.local_accounts)
    api.app.dependency_overrides[get_owner_directory] = lambda: owners
    connection = await verified_connection(api.store, OWNER, models=(MODEL,))
    api.connection = connection
    create = api.create

    async def create_on_connection(prompt: str = "fix it", **fields: Any) -> dict[str, Any]:
        return await create(
            prompt, **{"model": MODEL, "model_connection_id": connection["id"], **fields}
        )

    api.create = create_on_connection
    api.manager = _Manager()
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
        lambda host: api.manager,
    )


async def _job(api, job_id: str) -> dict[str, Any]:
    async with api.pool.acquire() as conn:
        return dict(
            await conn.fetchrow(
                "SELECT state, cancel_requested FROM agent_jobs WHERE id = $1", job_id
            )
        )


async def _residency(api, thread_id: str) -> str:
    async with api.pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT residency_status FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
            thread_id,
        )


async def _end_turn(api, turn: dict[str, Any]) -> None:
    assert await api.store.attempt_commands.transition(
        job_id=turn["job_id"],
        attempt_id=turn["attempt_id"],
        lease_generation=turn["lease_generation"],
        to_state=CANCELLED,
        detail="stopped",
    )


async def test_revocation_stops_a_running_turn_and_holds_reapproval_until_it_ends(api):
    job = await api.create()
    turn = await api.start(job)
    waiting = await api.send(job["thread_id"], "after this")
    assert waiting.status_code in (200, 201, 202), waiting.text

    revoked = await act(api.store, OWNER, "revoke")
    generation = revoked.account.version
    complete = await terminate_owner_access(api.store, OWNER, generation)

    assert complete is False  # the turn has been asked to stop, not stopped yet
    assert await _job(api, job["id"]) == {"state": "running", "cancel_requested": True}
    # Its residency ends with it: until then the host may settle the chat's context.
    assert await _residency(api, job["thread_id"]) == "hot"
    assert ("stop", job["thread_id"], f"attempt:{turn['attempt_id']}") in api.manager.calls
    assert (await api.queue(job["thread_id"]))["queue_paused_reason"] == "stopped"
    token = f"account-access:{OWNER}:{generation}"
    assert ("suspend", job["thread_id"], token) in api.manager.calls
    assert ("delete", "term-1") in api.manager.calls and ("delete", "term-2") in api.manager.calls
    assert api.manager.calls[-1] == ("resume", job["thread_id"], token)
    with pytest.raises(AccountTransitionRefused) as refused:
        await act(api.store, OWNER, "approve")
    assert refused.value.code == "access_cleanup_pending"

    await _end_turn(api, turn)
    assert await _residency(api, job["thread_id"]) == "none"
    assert await enforce_ended_access(api.store) == 1
    assert await api.store.local_accounts.open_terminations(limit=10) == []
    approved = await act(api.store, OWNER, "approve")
    assert approved.account.admission_status == "approved"


async def test_an_attempt_admitted_before_revocation_cannot_establish_a_residency_after(api):
    job = await api.create()
    claim = await api.claim(job["id"])
    thread_id = claim["thread_id"]
    reserved = await api.store.sandbox.reserve_thread_sandbox(
        thread_id=thread_id,
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=queue._HOST,
        sandbox_id=f"asbx_{thread_id}",
        container_name=f"chat-{thread_id}",
        runtime_id="claude-code",
        runtime_version=claim.get("runtime_version"),
        sandbox_image_digest=queue._IMAGE_DIGEST,
        execution_profile=claim["execution_profile"],
    )
    assert await api.store.sandbox.mark_thread_sandbox_running(
        thread_id=thread_id,
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        sandbox_generation=reserved["generation"],
        activation_generation=reserved["activation_generation"],
        container_id=f"container-{thread_id}",
        context_status="new",
    )
    # Paused here, between admission and residency: the revocation commits.
    await act(api.store, OWNER, "revoke")
    established = await api.store.residency.establish_residency(
        thread_id=thread_id,
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=queue._HOST,
        sandbox_id=reserved["sandbox_id"],
        ttl_seconds=1800,
    )
    assert established is None


async def _beat(api, key: tuple[str, int]) -> bool:
    beat = await api.store.residency.heartbeat_residencies(
        residencies=[key], ttl_seconds=1800, host=queue._HOST
    )
    return key in beat


async def test_an_idle_member_is_not_extended_once_access_ends(api):
    job = await api.create()
    turn = await api.start(job)
    await api.finish(turn)
    key = (job["thread_id"], turn["residency_generation"])
    assert await _beat(api, key)
    await act(api.store, OWNER, "suspend")
    # Before any termination pass: the beat itself refuses.
    assert not await _beat(api, key)


async def _residency_ends(api, thread_id: str) -> Any:
    return await api.pool.fetchval(
        "SELECT residency_ends_at FROM agent_thread_sandbox_memberships WHERE thread_id = $1 "
        "AND residency_ends_generation = residency_generation",
        thread_id,
    )


@pytest.mark.parametrize("terminated", [True, False], ids=["pass-ran", "pass-failed"])
async def test_a_running_member_is_extended_only_until_its_turn_must_have_ended(api, terminated):
    """Refused at once, its host would close the process, and the chat would be lost."""
    job = await api.create()
    turn = await api.start(job)
    key = (job["thread_id"], turn["residency_generation"])
    suspended = await act(api.store, OWNER, "suspend")
    # The beat itself sets the time: whatever ends the account's work may not come.
    assert await _beat(api, key)
    ends = await _residency_ends(api, job["thread_id"])
    assert ends is not None

    if terminated:
        await terminate_owner_access(api.store, OWNER, suspended.account.version)
    assert await _beat(api, key)
    assert await _residency_ends(api, job["thread_id"]) == ends
    await api.pool.execute(
        "UPDATE agent_thread_sandbox_memberships SET residency_ends_at = NOW() "
        "WHERE thread_id = $1 AND residency_ends_at > NOW()",
        job["thread_id"],
    )
    assert not await _beat(api, key)
    await close_due_residencies(api.store)
    assert await _residency(api, job["thread_id"]) == "none"
    assert ("residency_lost", job["thread_id"]) in api.manager.calls


async def test_a_queued_turn_is_refused_at_claim_and_cancelled_by_the_pass(api):
    job = await api.create()
    revoked = await act(api.store, OWNER, "revoke")
    response = await api.client.post("/v1/agent/worker/claim", json=_claim_body("w"))
    # The claim reads the denial and ends the turn instead of running it.
    assert response.status_code in (200, 403), response.text
    if response.status_code == 200:
        assert response.json() is None
    assert await terminate_owner_access(api.store, OWNER, revoked.account.version)
    assert (await _job(api, job["id"]))["state"] in ("cancelled", "failed")


async def test_an_unacknowledged_terminal_cleanup_keeps_the_record_open(api):
    job = await api.create()
    turn = await api.start(job)
    api.manager.fail_suspend = True
    revoked = await act(api.store, OWNER, "revoke")
    generation = revoked.account.version
    assert not await terminate_owner_access(api.store, OWNER, generation)
    async with api.pool.acquire() as conn:
        outcome = await conn.fetchval(
            "SELECT last_outcome FROM agent_local_access_terminations WHERE account_id = $1",
            OWNER,
        )
    assert outcome == "terminals_pending"
    assert not any(call[0] == "delete" for call in api.manager.calls)
    api.manager.fail_suspend = False
    await _end_turn(api, turn)
    assert await terminate_owner_access(api.store, OWNER, generation)
    assert await api.store.local_accounts.open_terminations(limit=10) == []


async def test_a_server_that_cannot_be_addressed_still_owes_its_terminals(api, monkeypatch):
    """Its address is refused for now: the record waits for it, and the account is out at once."""
    job = await api.create()
    await api.run(job)
    routed = sandbox_manager_routing.sandbox_manager_for_host
    monkeypatch.setattr(sandbox_manager_routing, "sandbox_manager_for_host", ROUTE)
    monkeypatch.setenv(sandbox_manager_routing.ENV_SANDBOX_MANAGER_HOSTS, "other.internal")
    await api.pool.execute(
        "UPDATE agent_runner_hosts SET broker_url = 'http://runner.internal:9000'"
    )
    suspended = await act(api.store, OWNER, "suspend")
    generation = suspended.account.version
    assert not await terminate_owner_access(api.store, OWNER, generation)
    # What the account may do ended with the suspension, whatever its server does.
    assert not permissions_for(await api.store.local_accounts.get_account(OWNER))
    assert await _residency(api, job["thread_id"]) == "none"
    assert (await _record_row(api))["last_outcome"] == "terminals_pending"

    # The address is right again: the next pass ends the terminals and closes the record.
    monkeypatch.setattr(sandbox_manager_routing, "sandbox_manager_for_host", routed)
    assert await enforce_ended_access(api.store) == 1
    assert api.manager.terminals == []
    assert await api.store.local_accounts.open_terminations(limit=10) == []


@pytest.mark.parametrize(
    ("status", "address"), [("online", None), ("disabled", "http://runner.internal:9000")]
)
async def test_a_server_that_can_never_be_asked_is_not_waited_for(
    api, monkeypatch, status, address
):
    """It never gave an address, or was removed with one that is refused."""
    await api.run(await api.create())
    monkeypatch.setattr(sandbox_manager_routing, "sandbox_manager_for_host", ROUTE)
    monkeypatch.setenv(sandbox_manager_routing.ENV_SANDBOX_MANAGER_HOSTS, "other.internal")
    await api.pool.execute(
        "UPDATE agent_runner_hosts SET broker_url = $1, status = $2", address, status
    )
    suspended = await act(api.store, OWNER, "suspend")
    assert await terminate_owner_access(api.store, OWNER, suspended.account.version)


_SILENT = SandboxManagerError(503, "unavailable", answered=False)


@pytest.mark.parametrize(
    ("status", "failure", "opened", "given_up"),
    [
        ("disabled", _SILENT, "2 hours", True),
        ("disabled", TimeoutError(), "2 hours", True),
        ("disabled", _SILENT, "30 minutes", False),
        ("disabled", SandboxManagerError(503, "busy"), "2 hours", False),
        ("offline", _SILENT, "2 hours", False),
    ],
)
async def test_only_a_removed_server_that_stays_silent_is_given_up(
    api, monkeypatch, status, failure, opened, given_up
):
    """An administrator took it away; any other server may still run the terminals."""
    await api.run(await api.create())
    await api.pool.execute("UPDATE agent_runner_hosts SET status = $1", status)
    monkeypatch.setattr(api.manager, "suspend_terminals", AsyncMock(side_effect=failure))
    suspended = await act(api.store, OWNER, "suspend")
    await api.pool.execute(
        "UPDATE agent_local_access_terminations SET created_at = NOW() - $1::text::interval", opened
    )
    ended = await terminate_owner_access(api.store, OWNER, suspended.account.version)
    assert ended is given_up


@pytest.mark.parametrize("child", ["athr_0000000000000000", "athr_ffffffffffffffff"])
async def test_a_pass_asks_the_host_for_a_chat_it_knows(api, monkeypatch, child):
    """A failed Fork's child stays a member of the group, but its host was never told of it."""
    job = await api.create()
    await api.run(job)
    # Fork ids are random, and may sort on either side of the source chat's.
    monkeypatch.setattr(session_fork, "new_thread_id", lambda: child)
    with monkeypatch.context() as away:
        away.setattr(
            "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
            lambda host: None,
        )
        await _fork(api, job, "one")
    members = await api.pool.fetch("SELECT thread_id FROM agent_thread_sandbox_memberships")
    assert {row["thread_id"] for row in members} == {job["thread_id"], child}

    revoked = await act(api.store, OWNER, "revoke")
    assert await terminate_owner_access(api.store, OWNER, revoked.account.version)

    asked = [call[:2] for call in api.manager.calls if call[0] in ("suspend", "list", "resume")]
    assert asked == [(name, job["thread_id"]) for name in ("suspend", "list", "resume")]
    assert api.manager.terminals == []


async def _record_row(api) -> dict[str, Any]:
    async with api.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT revision, completed_at, last_outcome FROM agent_local_access_terminations "
            "WHERE account_id = $1",
            OWNER,
        )
    return dict(row)


async def test_a_terminal_reopened_while_a_pass_finishes_keeps_the_record_open(api, monkeypatch):
    """Pass A cleans up, pauses before closing; a late terminal reopens; A must not close it."""
    job = await api.create()
    await api.run(job)
    revoked = await act(api.store, OWNER, "revoke")
    generation = revoked.account.version

    accounts = api.store.local_accounts
    real_record = accounts.record_termination_attempt
    reached, release = asyncio.Event(), asyncio.Event()

    async def paused_record(**kwargs: Any) -> bool:
        reached.set()
        await release.wait()
        return await real_record(**kwargs)

    monkeypatch.setattr(accounts, "record_termination_attempt", paused_record)
    pass_a = asyncio.create_task(terminate_owner_access(api.store, OWNER, generation))
    await asyncio.wait_for(reached.wait(), 10)
    # A has frozen, killed and released the group's terminals and found no turn.
    assert api.manager.terminals == []
    assert ("resume", job["thread_id"], f"account-access:{OWNER}:{generation}") in (
        api.manager.calls
    )

    # B: a request admitted before the revocation opens a terminal now, and
    # its own kill fails.
    api.manager.terminals.append("late")
    api.manager.fail_delete = True
    with pytest.raises(HTTPException) as refused:
        async with terminal_open_fence(api.store, OWNER, api.manager, job["thread_id"]) as opened:
            opened["terminal"] = {"id": "late"}
    assert refused.value.status_code == 403
    assert (await _record_row(api))["revision"] == 2

    release.set()
    assert await asyncio.wait_for(pass_a, 10) is False
    row = await _record_row(api)
    assert row["completed_at"] is None and row["last_outcome"] == "reopened"
    with pytest.raises(AccountTransitionRefused) as blocked:
        await act(api.store, OWNER, "approve")
    assert blocked.value.code == "access_cleanup_pending"

    # The next pass sees the open record, kills the late terminal and closes it.
    monkeypatch.setattr(accounts, "record_termination_attempt", real_record)
    api.manager.fail_delete = False
    assert await enforce_ended_access(api.store) == 1
    assert api.manager.terminals == []
    assert ("delete", "late") in api.manager.calls
    assert (await _record_row(api))["completed_at"] is not None
    assert (await act(api.store, OWNER, "approve")).account.admission_status == "approved"


async def test_a_pass_in_flight_excludes_other_passes_and_approval(api):
    """Hold pass A inside a host call: nothing else may run, and approval cannot commit."""
    first = await api.create()
    await api.run(first)
    revoked = await act(api.store, OWNER, "revoke")
    generation = revoked.account.version
    api.manager.hold = asyncio.Event()
    pass_a = asyncio.create_task(terminate_owner_access(api.store, OWNER, generation))
    await asyncio.wait_for(api.manager.entered.wait(), 10)
    suspends = sum(call[0] == "suspend" for call in api.manager.calls)

    # Another pass, from the record or from the sweep, finds the lock taken.
    for other in (generation, None):
        assert await asyncio.wait_for(terminate_owner_access(api.store, OWNER, other), 5) is False
    assert sum(call[0] == "suspend" for call in api.manager.calls) == suspends
    # Approval cannot commit while A is in flight, even once the record looks done.
    with pytest.raises(AccountTransitionRefused) as refused:
        await act(api.store, OWNER, "approve")
    assert refused.value.code == "access_cleanup_pending"
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_access_terminations SET completed_at = NOW() WHERE account_id = $1",
            OWNER,
        )
    with pytest.raises(AccountTransitionRefused) as refused:
        await act(api.store, OWNER, "approve")
    assert refused.value.code == "access_cleanup_pending"
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_access_terminations SET completed_at = NULL WHERE account_id = $1",
            OWNER,
        )

    api.manager.hold.set()
    assert await asyncio.wait_for(pass_a, 10) is True
    assert api.manager.terminals == []
    await act(api.store, OWNER, "approve")

    # New work under the new approval: a running turn with its residency.
    second = await api.create()
    turn = await api.start(second)
    suspends = sum(call[0] == "suspend" for call in api.manager.calls)
    # The old generation's pass runs late and must touch none of it.
    assert await terminate_owner_access(api.store, OWNER, generation)
    assert await _job(api, second["id"]) == {"state": "running", "cancel_requested": False}
    assert await _residency(api, turn["thread_id"]) != "none"
    assert sum(call[0] == "suspend" for call in api.manager.calls) == suspends


async def _job_row(api, job_id: str) -> dict[str, Any]:
    async with api.pool.acquire() as conn:
        return dict(await conn.fetchrow("SELECT * FROM agent_jobs WHERE id = $1", job_id))


async def test_revocation_closes_a_member_running_on_the_owner_connection(api):
    """The member's process holds the owner's provider key; revocation takes it away."""
    job = await api.create()
    turn = await api.start(job)
    row = await _job_row(api, job["id"])
    assert (row["model"], row["model_connection_id"]) == (MODEL, api.connection["id"])
    residency = {"thread_id": job["thread_id"], "generation": turn["residency_generation"]}
    access = await connection_residency_credential(api.store, row, row=residency)
    assert access.api_key == TEST_API_KEY and access.connection_id == api.connection["id"]

    revoked = await act(api.store, OWNER, "revoke")
    # From the commit, before any pass: the key is bound to no residency again.
    with pytest.raises(ModelConnectionUnusable) as unusable:
        await connection_residency_credential(api.store, row, row=residency)
    assert unusable.value.reason == "changed"

    generation = revoked.account.version
    assert not await terminate_owner_access(api.store, OWNER, generation)
    assert ("stop", job["thread_id"], f"attempt:{turn['attempt_id']}") in api.manager.calls
    assert await _job(api, job["id"]) == {"state": "running", "cancel_requested": True}

    # The runner reports the end; the process, which holds the key, closes with it.
    await api.finish(turn, "cancelled")
    assert await _residency(api, job["thread_id"]) == "none"
    assert ("residency_lost", job["thread_id"]) in api.manager.calls
    assert await enforce_ended_access(api.store) == 1
    await act(api.store, OWNER, "approve")
    # Approval resumes nothing: the stopped turn is not run again on the key.
    assert (await _job(api, job["id"]))["state"] == "cancelled"
    response = await api.client.post("/v1/agent/worker/claim", json=_claim_body("w"))
    assert response.status_code == 200 and response.json() is None, response.text
