"""The claim hand-over's steps, each against a store that records what it was asked."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from cloud_agent.application import conversation_access
from cloud_agent.application.conversation_access import (
    AGENT_ACCESS_WITHDRAWN,
    AgentAccessUnavailable,
    Allowed,
    Denied,
    Unknown,
)
from cloud_agent.application.turns import turn_claim
from cloud_agent.application.turns.turn_claim import (
    claim_environment,
    claim_fence,
    claim_ssh_access,
    hand_over_claim,
    mcp_bindings,
    require_entitled_repository,
    require_owner_agent_access,
)
from cloud_agent.application.workspace.sandbox_incidents import SandboxNotes
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.execution import FAILED
from cloud_agent.environments.environments import EnvironmentAccessRevoked
from cloud_agent.memory import memory_tool
from cloud_agent.schemas.workers import WorkerClaimAttestation
from cloud_agent.source_control.entitlement import RepoAccessUnavailable, RepoNotAllowed
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentVariable
from cloud_agent_shared.kept_logins import KeptLogin
from cloud_agent_shared.runtime_catalog import runtimes_supporting_mcp

_FENCE = {"job_id": "ajob_1", "attempt_id": 7, "lease_generation": 3}


def _claim(**overrides: Any) -> dict[str, Any]:
    claim: dict[str, Any] = {
        "id": "ajob_1",
        "attempt_id": 7,
        "lease_generation": 3,
        "user_id": "owner",
        "thread_id": "athr_1",
        "repo": "owner/name",
        "runtime": runtimes_supporting_mcp()[0],
    }
    claim.update(overrides)
    return claim


def _store() -> Any:
    return SimpleNamespace(
        attempt_commands=SimpleNamespace(release_claim=AsyncMock(), transition=AsyncMock()),
        environments=SimpleNamespace(environment_for_claim=AsyncMock()),
        environment_snapshots=SimpleNamespace(snapshot_for_claim=AsyncMock()),
        ssh_servers=SimpleNamespace(ssh_group_state=AsyncMock(return_value=None)),
        source_control=object(),
        host_pool=object(),
        mcp=object(),
    )


def _released(store: Any) -> None:
    store.attempt_commands.release_claim.assert_awaited_once_with(**_FENCE)
    store.attempt_commands.transition.assert_not_awaited()


def _failed(store: Any, detail: str) -> None:
    store.attempt_commands.transition.assert_awaited_once_with(
        **_FENCE, to_state=FAILED, detail=detail
    )
    store.attempt_commands.release_claim.assert_not_awaited()


def test_the_fence_names_the_attempt_and_its_lease() -> None:
    assert claim_fence(_claim()) == _FENCE


async def test_an_unconfirmed_owner_hands_the_claim_back(monkeypatch) -> None:
    unknown = Unknown(AgentAccessUnavailable("down"))
    monkeypatch.setattr(turn_claim, "account_access", AsyncMock(return_value=unknown))
    store = _store()

    with pytest.raises(Unavailable) as raised:
        await require_owner_agent_access(store, object(), _claim())

    assert raised.value.type == "agent_access_unavailable"
    _released(store)


async def test_a_withdrawn_owner_ends_the_turn(monkeypatch) -> None:
    denied = Denied(Refused("forbidden", "agent_access_denied", AGENT_ACCESS_WITHDRAWN))
    monkeypatch.setattr(turn_claim, "account_access", AsyncMock(return_value=denied))
    store = _store()

    with pytest.raises(Refused) as raised:
        await require_owner_agent_access(store, object(), _claim())

    assert (raised.value.kind, raised.value.type) == ("forbidden", "agent_access_denied")
    _failed(store, AGENT_ACCESS_WITHDRAWN)


async def test_a_permitted_owner_leaves_the_claim_alone(monkeypatch) -> None:
    monkeypatch.setattr(turn_claim, "account_access", AsyncMock(return_value=Allowed()))
    store = _store()

    await require_owner_agent_access(store, object(), _claim())

    store.attempt_commands.release_claim.assert_not_awaited()
    store.attempt_commands.transition.assert_not_awaited()


async def test_a_temporary_workspace_has_no_repository_to_check(monkeypatch) -> None:
    lookup = AsyncMock()
    monkeypatch.setattr(conversation_access, "require_entitled_repo", lookup)

    await require_entitled_repository(_store(), _claim(repo=None), app_credentials=None)

    lookup.assert_not_awaited()


async def test_an_unreadable_repository_lookup_hands_the_claim_back(monkeypatch) -> None:
    monkeypatch.setattr(
        conversation_access,
        "require_entitled_repo",
        AsyncMock(side_effect=RepoAccessUnavailable("GitHub is down")),
    )
    store = _store()

    with pytest.raises(Unavailable) as raised:
        await require_entitled_repository(store, _claim(), app_credentials=None)

    assert (raised.value.type, raised.value.message) == (
        "source_control_unavailable",
        "GitHub is down",
    )
    _released(store)


async def test_a_repository_not_allowed_ends_the_turn(monkeypatch) -> None:
    monkeypatch.setattr(
        conversation_access,
        "require_entitled_repo",
        AsyncMock(side_effect=RepoNotAllowed("not yours")),
    )
    store = _store()

    with pytest.raises(Refused) as raised:
        await require_entitled_repository(store, _claim(), app_credentials=None)

    assert raised.value.type == "repo_not_allowed"
    _failed(store, "not yours")


async def test_a_chat_without_an_environment_reads_none() -> None:
    store = _store()

    assert await claim_environment(store, _claim(), WorkerClaimAttestation()) == (None, None)

    store.environments.environment_for_claim.assert_not_awaited()


async def test_an_environment_that_requires_nothing_is_not_handed_over() -> None:
    store = _store()
    store.environments.environment_for_claim.return_value = SimpleNamespace(required=False)

    result = await claim_environment(
        store, _claim(environment_binding_id="aenv_1"), WorkerClaimAttestation()
    )

    assert result == (None, None)
    store.environment_snapshots.snapshot_for_claim.assert_not_awaited()


async def test_a_host_without_a_sandbox_manager_gets_an_environment_claim_back(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_job",
        AsyncMock(return_value=None),
    )
    store = _store()
    store.environments.environment_for_claim.return_value = BoundEnvironment(
        binding_id="aenv_1",
        variables=[EnvironmentVariable(name="TOKEN", value="private-example")],
    )

    with pytest.raises(Unavailable) as raised:
        await claim_environment(
            store, _claim(environment_binding_id="aenv_1"), WorkerClaimAttestation()
        )

    assert raised.value.type is None
    assert raised.value.message.startswith("Waiting for environment-capable host")
    _released(store)


async def test_a_revoked_team_environment_ends_the_turn() -> None:
    store = _store()
    store.environments.environment_for_claim.side_effect = EnvironmentAccessRevoked("left team")

    with pytest.raises(Refused) as raised:
        await claim_environment(
            store, _claim(environment_binding_id="aenv_1"), WorkerClaimAttestation()
        )

    assert raised.value.type == "team_environment_revoked"
    _failed(store, "left team")


async def test_a_group_without_ssh_servers_hands_over_no_access() -> None:
    store = _store()

    assert await claim_ssh_access(store, _claim()) == (None, None)

    store.attempt_commands.release_claim.assert_not_awaited()


async def test_ssh_keys_the_deployment_cannot_decrypt_hand_the_claim_back(monkeypatch) -> None:
    def no_key() -> Any:
        raise CredentialCipherError("credential encryption key is not configured")

    monkeypatch.setattr(turn_claim, "ssh_key_cipher", no_key)
    store = _store()
    store.ssh_servers.ssh_group_state.return_value = {"revision": 1, "members": []}

    with pytest.raises(Unavailable) as raised:
        await claim_ssh_access(store, _claim())

    assert raised.value.message == "Waiting for available encryption"
    _released(store)


async def test_a_runtime_without_mcp_resolves_no_bindings(monkeypatch) -> None:
    resolve = AsyncMock()
    monkeypatch.setattr(turn_claim, "resolve_for_thread", resolve)

    assert await mcp_bindings(_store(), _claim(runtime="no-such-runtime")) == ([], [])

    resolve.assert_not_awaited()


async def test_the_memory_tools_follow_the_threads_own_bindings(monkeypatch) -> None:
    monkeypatch.setattr(turn_claim, "resolve_for_thread", AsyncMock(return_value=[]))
    monkeypatch.setattr(turn_claim, "split_bindings", lambda _bindings: (["deepwiki"], []))
    monkeypatch.setattr(turn_claim.web_search, "configured", lambda: False)

    aliases, servers = await mcp_bindings(_store(), _claim())

    assert aliases == ["deepwiki", memory_tool.RUNTIME_SERVER_ID]
    assert servers == []


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (Unknown(AgentAccessUnavailable("down")), Unavailable),
        (Denied(Refused("forbidden", "agent_access_denied", AGENT_ACCESS_WITHDRAWN)), Refused),
    ],
)
async def test_a_refusal_stops_the_steps(monkeypatch, answer, error) -> None:
    monkeypatch.setattr(turn_claim, "account_access", AsyncMock(return_value=answer))
    lookup = AsyncMock()
    monkeypatch.setattr(conversation_access, "require_entitled_repo", lookup)
    store = _store()

    with pytest.raises(error):
        await hand_over_claim(
            store,
            _claim(),
            app_credentials=None,
            owners=object(),
            attestation=WorkerClaimAttestation(),
            host="runner-a",
        )

    lookup.assert_not_awaited()
    store.ssh_servers.ssh_group_state.assert_not_awaited()


@pytest.mark.parametrize("subscription", [True, False])
async def test_only_a_subscription_turn_is_handed_its_owners_kept_sign_in(
    monkeypatch, subscription
) -> None:
    kept = KeptLogin(runtime="codex", state="none")
    monkeypatch.setattr(turn_claim, "mint_worker_token", lambda **_fence: "ajt.a.b")
    monkeypatch.setattr(
        turn_claim,
        "claim_model_connection",
        AsyncMock(return_value=SimpleNamespace(subscription=subscription)),
    )
    looked_up = AsyncMock(return_value=kept)
    monkeypatch.setattr(turn_claim, "claim_kept_login", looked_up)
    monkeypatch.setattr(turn_claim, "mint_clone_token", AsyncMock(return_value=None))
    store = _store()

    credentials = await turn_claim._mint_credentials(
        store, _claim(runtime="codex"), [], app_credentials=None
    )

    assert credentials.kept_login == (kept if subscription else None)
    if subscription:
        looked_up.assert_awaited_once_with(store, user_id="owner", runtime="codex")
    else:
        looked_up.assert_not_awaited()


@pytest.mark.parametrize(
    ("sandbox", "branch"),
    [
        (None, "agent/athr_1"),
        ({"origin_thread_id": "athr_1"}, "agent/athr_1"),
        # A new chat in the workspace of another one works on that one's branch.
        ({"origin_thread_id": "athr_first"}, "agent/athr_first"),
    ],
)
async def test_the_manifest_names_the_branch_the_workspace_is_on(
    monkeypatch: pytest.MonkeyPatch, sandbox: dict[str, Any] | None, branch: str
) -> None:
    monkeypatch.setattr(turn_claim, "claim_agent_memories", AsyncMock(return_value=None))
    monkeypatch.setattr(turn_claim, "sandbox_notes", AsyncMock(return_value=SandboxNotes()))
    store = SimpleNamespace(agent_memory=object(), sandbox_incidents=object())
    claim = _claim(
        repo=None,
        task_prompt="go on",
        project_name="Shop",
        thread_repositories=[{"repo": "org/api", "mount_path": "api"}],
        thread_sandbox=sandbox,
    )

    prompt, _ = await turn_claim._task_prompt(store, claim, None)  # type: ignore[arg-type]

    assert f"`/workspace/api/` -> `org/api` (branch `{branch}`)" in prompt
