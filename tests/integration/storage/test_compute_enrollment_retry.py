"""Setting up a server whose Host registered but never received its credential."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.compute_workflow import rig, run_next

from cloud_agent.domain.host_pool import HOST_ENROLLING, HOST_ONLINE, hash_secret
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.host_bootstrap import BootstrapResult

if TYPE_CHECKING:
    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _Node:
    """A server that enrolls the way ``sandbox_host.sh`` and the runner do.

    A saved credential is used before a token. With neither, the recipe refuses to start.
    """

    def __init__(self, hosts: PostgresHostPoolRepository) -> None:
        self.hosts = hosts
        self.credential: str | None = None
        #: Whether the answer to the next registration, or the heartbeat after it, is lost.
        self.loses_answer = False
        self.loses_heartbeat = False
        self.tokens: list[str | None] = []

    async def deploy(self, node, profile, intent, token):
        self.tokens.append(None if token is None else token.get_secret_value())
        blocked = await self._start(intent.host, self.tokens[-1])
        return BootstrapResult(
            ready=not blocked,
            host=intent.host,
            deployment_sha=profile.deployment_sha,
            blocked_reasons=(blocked,) if blocked else (),
        )

    async def _start(self, host: str, token: str | None) -> str:
        if self.credential is None:
            if token is None:
                return "host_deployment_failed"
            credential = f"credential-{len(self.tokens)}"
            assert await self.hosts.consume_enroll_token(token_hash=hash_secret(token), host=host)
            await self.hosts.register_host(
                host=host,
                credential_hash=hash_secret(credential),
                enrollment_token_hash=hash_secret(token),
                slots_total=2,
            )
            if self.loses_answer:
                self.loses_answer = False
                return "host_readiness_failed"
            self.credential = credential
        if self.loses_heartbeat:
            self.loses_heartbeat = False
            return "host_readiness_failed"
        beat = await self.hosts.record_host_heartbeat(
            host=host, credential_hash=hash_secret(self.credential)
        )
        return "" if beat is not None else "host_readiness_failed"


async def _setup(store, hosts, monkeypatch):
    r = await rig(store, hosts, monkeypatch)
    node = _Node(hosts)
    r.bootstrap.deploy.side_effect = node.deploy
    return r, node


async def _host_of(r) -> str:
    return (await r.repo.get_allocation(r.op["allocation_id"]))["hosts"][0]["host"]


async def test_a_retry_after_a_lost_registration_answer_enrolls_the_host(
    host_pool_store, hosts, monkeypatch
):
    r, node = await _setup(host_pool_store, hosts, monkeypatch)
    node.loses_answer = True

    first = await run_next(r)

    assert first["state"] == "blocked"
    host = await hosts.get_host(host=await _host_of(r))
    assert host["enrolled"] and host["last_heartbeat_at"] is None
    await r.repo.retry_operation(first["id"])
    second = await run_next(r)
    assert second["state"] == "succeeded", second
    assert None not in node.tokens and len(set(node.tokens)) == 2


async def test_no_token_from_its_setup_can_replace_a_host_that_works(
    host_pool_store, hosts, monkeypatch
):
    r, node = await _setup(host_pool_store, hosts, monkeypatch)
    node.loses_heartbeat = True
    first = await run_next(r)
    assert first["state"] == "blocked"
    kept = node.credential
    await r.repo.retry_operation(first["id"])

    assert (await run_next(r))["state"] == "succeeded"

    # The node had its credential, so the retry's token was never spent.
    assert node.credential == kept
    spent, unspent = (hash_secret(token) for token in node.tokens)
    name = await _host_of(r)
    assert not await hosts.consume_enroll_token(token_hash=unspent, host=name)
    # Nor does a registration that spent its token just before setup finished.
    with pytest.raises(StorageConflict) as refused:
        await hosts.register_host(
            host=name, credential_hash=hash_secret("another"), enrollment_token_hash=spent
        )
    assert refused.value.code is ConflictCode.ENROLLMENT_TOKEN_REMOVED
    working = await hosts.authenticate_host(host=name, credential_hash=hash_secret(kept))
    assert working is not None and working["status"] == HOST_ONLINE


async def test_an_administrator_can_still_enroll_a_working_host_again(
    host_pool_store, hosts, monkeypatch
):
    r, _ = await _setup(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    name = await _host_of(r)
    token = hash_secret("issued-by-an-administrator")
    await hosts.issue_enroll_token(token_hash=token, host=name, ttl_seconds=900)

    assert await hosts.consume_enroll_token(token_hash=token, host=name)
    replaced = await hosts.register_host(
        host=name, credential_hash=hash_secret("rebuilt"), enrollment_token_hash=token
    )

    assert replaced["status"] == HOST_ENROLLING
