"""Turns on an owner's own vendor subscription: offered per agent, never holding a key."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from cloud_agent import settings
from cloud_agent.api.workspace import _member_sign_in
from cloud_agent.application.model_connections import (
    access_for_job,
    claim_model_connection,
    residency_credential,
    resolve_turn_connection,
)
from cloud_agent.application.subscriptions import (
    require_subscription,
    subscription_offers,
    subscription_sources,
)
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.model_connections import ModelConnectionUnusable
from cloud_agent.domain.subscriptions import (
    CATEGORY,
    SUBSCRIPTION_SETTINGS,
    enabled_key,
    keep_key,
)
from cloud_agent.schemas.workspace import AgentTerminalSessionCreateRequest
from cloud_agent_shared.model_connections import ProtocolPlan

CLAUDE = "sub_claude-code"
CODEX = "sub_codex"
ANTIGRAVITY = "sub_antigravity"


@pytest.fixture(autouse=True)
def offer(monkeypatch):
    """Install committed settings snapshots, and restore the process state after."""
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    revision = 0

    def save(changes: dict[str, Any]) -> None:
        nonlocal revision
        revision += 1
        settings.apply_settings(revision, settings.encode_changes(changes))

    return save


class _NoConnections:
    """A subscription has no row: any read of the connection store is a bug."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"a subscription read the connection store ({name})")


def _job(**changes: Any) -> dict[str, Any]:
    return {
        "id": "ajob_1",
        "attempt_id": 7,
        "lease_generation": 1,
        "user_id": "owner",
        "thread_id": "athr_1",
        "runtime": "codex",
        "model": "gpt-6.2-sol",
        "reasoning_effort": None,
        "model_connection_id": CODEX,
        **changes,
    }


def test_every_agent_is_off_until_the_administrator_turns_it_on() -> None:
    keys = {setting.key for setting in SUBSCRIPTION_SETTINGS}
    assert keys == {
        enabled_key("claude-code"),
        enabled_key("codex"),
        keep_key("codex"),
        enabled_key("grok"),
        keep_key("grok"),
        enabled_key("muse"),
        keep_key("muse"),
        enabled_key("antigravity"),
    }
    assert all(setting.category == CATEGORY for setting in SUBSCRIPTION_SETTINGS)
    assert all(key in settings.SETTINGS_BY_KEY for key in keys)
    assert subscription_offers() == []
    assert subscription_sources({"codex": ("gpt-6.2-sol",)}) == []


def test_an_agent_turned_on_offers_the_models_the_owners_cli_listed(offer) -> None:
    offer({enabled_key("claude-code"): True})
    assert subscription_sources({"claude-code": ("opus", "sonnet"), "codex": ("gpt-6",)}) == [
        {
            "id": CLAUDE,
            "name": "Claude",
            "agent": "Claude Code",
            "enabled": True,
            "models": ["opus", "sonnet"],
            "model_runtimes": {"opus": ["claude-code"], "sonnet": ["claude-code"]},
            # Claude Code chooses its own level on a Claude plan: Auto only.
            "model_efforts": {},
        }
    ]


def test_until_the_owners_cli_lists_models_the_vendors_defaults_are_offered(offer) -> None:
    offer({enabled_key("grok"): True})
    (source,) = subscription_sources({})
    assert source["models"] == ["grok-4.7", "grok-4.6", "grok-4.5"]
    assert source["model_runtimes"] == {model: ["grok"] for model in source["models"]}


def test_antigravity_offers_the_levels_google_documents_for_each_model(offer) -> None:
    """Its thinking level is set apart from the model id; a model Google names no level for is Auto only."""
    offer({enabled_key("antigravity"): True})
    (source,) = subscription_sources(
        {"antigravity": ("gemini-4-neon", "gemini-4-carbon", "gemini-4-flash")}
    )
    assert source["models"] == ["gemini-4-neon", "gemini-4-carbon", "gemini-4-flash"]
    assert source["model_efforts"] == {
        "gemini-4-neon": {
            "antigravity": {
                "status": "supported",
                "levels": ["low", "medium", "high", "xhigh"],
                "source": "subscription_vendor",
            }
        },
        "gemini-4-carbon": {
            "antigravity": {
                "status": "supported",
                "levels": ["low", "medium", "high"],
                "source": "subscription_vendor",
            }
        },
    }


def test_antigravity_runs_at_a_level_google_documents_for_the_model(offer) -> None:
    offer({enabled_key("antigravity"): True})
    plan = require_subscription(
        ANTIGRAVITY,
        runtime="antigravity",
        model="gemini-4-hydrogen",
        reasoning_effort="xhigh",
    )
    assert plan == ProtocolPlan("chat_completions", "chat_completions")


@pytest.mark.parametrize(
    ("model", "effort", "reason", "offered"),
    [
        ("gemini-4-carbon", "xhigh", "effort_level_unsupported", ["low", "medium", "high"]),
        ("gemini-4-flash", "high", "subscription_effort_auto", []),
    ],
)
def test_a_level_google_does_not_document_for_the_model_is_refused(
    offer, model, effort, reason, offered
) -> None:
    offer({enabled_key("antigravity"): True})
    with pytest.raises(ModelConnectionUnusable) as refused:
        require_subscription(
            ANTIGRAVITY, runtime="antigravity", model=model, reasoning_effort=effort
        )
    assert refused.value.reason == reason
    assert refused.value.offered == offered


def test_no_setting_lists_a_subscriptions_models_any_longer() -> None:
    with pytest.raises(ValueError, match="Unknown setting"):
        settings.encode_changes({"subscription.codex.models": "gpt-6.2-sol"})


def test_a_model_the_defaults_do_not_name_runs_and_its_vendor_decides(offer) -> None:
    offer({enabled_key("codex"): True})
    plan = require_subscription(CODEX, runtime="codex", model="gpt-6.1-sol")
    assert plan == ProtocolPlan("responses", "responses")


@pytest.mark.parametrize(
    ("source", "changes", "reason"),
    [
        (CODEX, {}, "subscription_unavailable"),
        (CODEX, {"runtime": "claude-code"}, "subscription_agent_mismatch"),
        ("sub_opencode", {"runtime": "opencode"}, "not_found"),
        (CODEX, {"model": "not a model"}, "subscription_model_unavailable"),
        (CODEX, {"reasoning_effort": "high"}, "subscription_effort_auto"),
    ],
)
def test_what_a_subscription_cannot_run_reads_as_that(offer, source, changes, reason) -> None:
    if reason != "subscription_unavailable":
        offer({enabled_key("codex"): True})
    turn = {"runtime": "codex", "model": "gpt-6.2-sol", "reasoning_effort": None, **changes}
    with pytest.raises(ModelConnectionUnusable) as refused:
        require_subscription(source, **turn)
    assert refused.value.reason == reason


@pytest.mark.parametrize(
    ("runtime", "model", "protocol"),
    [
        ("claude-code", "opus", "anthropic_messages"),
        ("codex", "gpt-6.2-sol", "responses"),
        ("grok", "grok-4.6", "chat_completions"),
    ],
)
async def test_a_turn_resolves_to_its_agent_protocol_without_reading_a_row(
    offer, runtime, model, protocol
) -> None:
    offer({enabled_key(runtime): True})
    row, plan = await resolve_turn_connection(
        _NoConnections(),
        user_id="owner",
        connection_id=f"sub_{runtime}",
        runtime=runtime,
        model=model,
    )
    assert row == {"id": f"sub_{runtime}", "subscription": True}
    assert (plan.upstream_protocol, plan.client_protocol) == (protocol, protocol)
    assert not plan.translated


async def test_the_claim_names_the_vendor_and_holds_no_secret(offer) -> None:
    offer({enabled_key("codex"): True})
    access = await access_for_job(_NoConnections(), _job())
    assert access is not None and access.subscription
    assert (access.api_key, access.relayed, access.local_token) == ("", False, "")
    assert access.base_url == "https://chatgpt.com"
    assert access.launch_fields()["inference_subscription"] == "1"
    assert access.secrets() == {}


def _claim_store() -> SimpleNamespace:
    return SimpleNamespace(
        model_connections=_NoConnections(),
        attempt_commands=SimpleNamespace(
            release_claim=AsyncMock(return_value=True), transition=AsyncMock(return_value=True)
        ),
    )


async def test_a_claim_on_a_sign_in_is_handed_over(offer) -> None:
    offer({enabled_key("codex"): True})
    store = _claim_store()
    access = await claim_model_connection(store, _job(), [])
    assert access.subscription
    store.attempt_commands.release_claim.assert_not_awaited()
    store.attempt_commands.transition.assert_not_awaited()


async def test_an_offer_turned_off_ends_the_next_claim() -> None:
    store = _claim_store()
    with pytest.raises(Refused):
        await claim_model_connection(store, _job(), [])
    store.attempt_commands.release_claim.assert_not_awaited()
    assert store.attempt_commands.transition.await_args.kwargs["detail"]


async def test_a_residency_gets_no_credential_and_binds_nothing(offer) -> None:
    offer({enabled_key("claude-code"): True})
    store = SimpleNamespace(
        model_connections=_NoConnections(),
        residency=SimpleNamespace(release_residency=AsyncMock(return_value=True)),
        attempt_commands=SimpleNamespace(transition=AsyncMock(return_value=True)),
    )
    job = _job(runtime="claude-code", model="opus", model_connection_id=CLAUDE)
    credential, revision, plan = await residency_credential(
        store,
        job=job,
        row={**job, "generation": 4},
        host="runner-a",
        fence={"job_id": "ajob_1", "attempt_id": 7, "lease_generation": 1},
    )
    assert (credential, revision, plan) == ("", 1, "anthropic_messages>anthropic_messages")
    store.residency.release_residency.assert_not_awaited()


def _sign_in_job(**changes: Any) -> dict[str, Any]:
    return {
        **_job(),
        "thread_sandbox": {"resident_slot_id": 2, "runtime_version": "0.145.0"},
        **changes,
    }


def test_a_sign_in_terminal_names_the_chats_member(offer) -> None:
    offer({enabled_key("codex"): True})
    assert _member_sign_in(_sign_in_job()) == {
        "runtime_id": "codex",
        "runtime_version": "0.145.0",
        "slot_id": 2,
        "thread_id": "athr_1",
        "keep": False,
    }
    # Where the deployment keeps the agent's sign-ins, the sign-in is one to keep.
    offer({enabled_key("codex"): True, keep_key("codex"): True})
    assert _member_sign_in(_sign_in_job())["keep"] is True


@pytest.mark.parametrize(
    ("changes", "offered", "error"),
    [
        # A chat on a model connection has no sign-in of its own.
        ({"model_connection_id": "mconn_" + "0" * 32}, True, "subscription_unavailable"),
        # Another agent's subscription is not this chat's.
        ({"model_connection_id": CLAUDE}, True, "subscription_unavailable"),
        ({}, False, "subscription_unavailable"),
        # The member has no place in the sandbox before its first turn.
        ({"thread_sandbox": {}}, True, "workspace_unavailable"),
        ({"thread_sandbox": None}, True, "workspace_unavailable"),
    ],
)
def test_a_sign_in_terminal_is_refused_where_there_is_nothing_to_sign_in_to(
    offer, changes, offered, error
) -> None:
    if offered:
        offer({enabled_key("codex"): True})
    with pytest.raises(HTTPException) as refused:
        _member_sign_in(_sign_in_job(**changes))
    assert refused.value.status_code == 409
    assert refused.value.detail["error"]["type"] == error


def test_a_terminal_is_a_shell_unless_sign_in_is_asked_for() -> None:
    assert AgentTerminalSessionCreateRequest().sign_in is False
    assert AgentTerminalSessionCreateRequest(sign_in=True).sign_in is True


async def test_the_sign_in_reaches_the_sandbox_manager_with_no_environment() -> None:
    import json

    import httpx

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "term"})

    sign_in = {"runtime_id": "codex", "runtime_version": None, "slot_id": 2, "thread_id": "t"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        manager = SandboxManagerClient("http://manager", "credential", client=client)
        await manager.create_terminal("workspace", rows=24, cols=80, sign_in=sign_in)
    (request,) = requests
    body = json.loads(request.content)
    assert body["sign_in"] == sign_in
    assert "environment" not in body and "action_id" not in body
