"""The models an owner's own sign-in offers, as each subscription CLI lists them at its start."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx
import pytest
from tests.unit.test_live_sessions import _live, _LiveProcess, _turn_lines

from cloud_agent_host.cli_connection import SubscriptionBaseUrl
from cloud_agent_host.cli_events.normalized_event import LIFECYCLE
from cloud_agent_host.drivers import TURN_STARTED, TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime, CodexRuntime
from cloud_agent_host.runtimes.acp.session import _offered_models
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.model_connections import MAX_MODELS
from cloud_agent_shared.subscription_models import MODELS_LISTED, listed_models

_CODEX_MODELS = {
    "data": [
        {"id": "gpt-6.2-sol", "model": "gpt-6.2-sol", "displayName": "GPT-6.2 Sol"},
        {"id": "gpt-6-luna", "model": "gpt-6-luna", "displayName": "GPT-6 Luna"},
    ],
    "nextCursor": None,
}


def _subscribed(context: Any, origin: str) -> Any:
    return replace(context, model_base_url=SubscriptionBaseUrl(origin), credential="")


def _sent(process: _LiveProcess) -> list[dict[str, Any]]:
    return [json.loads(line) for line in process.sent]


def test_listed_models_keeps_the_model_ids_once_each_in_order_and_bounded() -> None:
    assert listed_models([" opus ", "opus", "not a model", None, 7, "sonnet"]) == (
        "opus",
        "sonnet",
    )
    many = [f"model-{index}" for index in range(MAX_MODELS + 4)]
    assert listed_models(many) == tuple(many[:MAX_MODELS])


def test_codex_on_a_sign_in_lists_its_models_before_its_thread_and_reports_them_once(
    tmp_path,
) -> None:
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    session = driver_for(CodexRuntime()).launch_live(_subscribed(context, "https://chatgpt.com"))
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "models-2", "result": _CODEX_MODELS},
        {"id": "thread-3", "result": {"thread": {"id": "thread-a"}}},
        {"id": "turn-4", "result": {"turn": {"id": "turn-a"}}},
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "completed"}}},
    )

    turn = session.start_turn(TurnInput(prompt="one", model="gpt-6.2-sol"))
    events = list(turn.iter_events())

    methods = [message.get("method") for message in _sent(process)]
    assert methods[:4] == ["initialize", "initialized", "model/list", "thread/start"]
    assert _sent(process)[2]["params"] == {}
    assert events[0].event_type == TURN_STARTED
    assert (events[1].event_type, events[1].payload) == (
        LIFECYCLE,
        {"phase": MODELS_LISTED, "runtime": "codex", "models": ["gpt-6.2-sol", "gpt-6-luna"]},
    )
    # The next turn on the same process reports nothing again.
    process.feed = _turn_lines(
        {"id": "turn-5", "result": {"turn": {"id": "turn-b"}}},
        {"method": "turn/completed", "params": {"turn": {"id": "turn-b", "status": "completed"}}},
    )
    second = session.start_turn(TurnInput(prompt="two", model="gpt-6.2-sol"))
    assert all(event.payload.get("phase") != MODELS_LISTED for event in second.iter_events())


def test_codex_whose_model_list_fails_still_starts_and_lists_nothing(tmp_path) -> None:
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    session = driver_for(CodexRuntime()).launch_live(_subscribed(context, "https://chatgpt.com"))
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "models-2", "error": {"code": -32601, "message": "method not found"}},
        {"id": "thread-3", "result": {"thread": {"id": "thread-a"}}},
    )

    session.ensure_started(model="gpt-6.2-sol", reasoning_effort=None)

    assert session.take_listed_models() is None
    assert session.runtime.session_id == "thread-a"


def test_codex_on_a_model_connection_asks_for_no_model_list(tmp_path) -> None:
    process = _LiveProcess()
    context, _ = _live(process, tmp_path, "codex")
    session = driver_for(CodexRuntime()).launch_live(context)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )

    session.ensure_started(model="gpt", reasoning_effort=None)

    assert "model/list" not in [message.get("method") for message in _sent(process)]
    assert session.take_listed_models() is None


def test_claude_on_a_sign_in_lists_its_models_from_initialize_and_keeps_every_other_line(
    tmp_path,
) -> None:
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_live(
        _subscribed(context, "https://api.anthropic.com")
    )
    changed = {"type": "system", "subtype": "status", "status": None}
    answer = {
        "type": "control_response",
        "response": {
            "subtype": "success",
            "request_id": "list-models",
            "response": {
                "models": [
                    {"value": "default", "displayName": "Default (recommended)"},
                    {"value": "opus", "displayName": "Opus 5.5"},
                    {"value": "sonnet", "displayName": "Sonnet 5.5"},
                    {"value": "claude-fable-5-1", "overflow": True},
                ]
            },
        },
    }
    process.feed = _turn_lines(
        changed,
        answer,
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
        {"type": "result", "subtype": "success"},
    )

    turn = session.start_turn(TurnInput(prompt="hi", model="opus"))
    events = list(turn.iter_events())

    first = json.loads(process.sent[0])
    assert first == {
        "type": "control_request",
        "request_id": "list-models",
        "request": {"subtype": "initialize"},
    }
    assert events[1].payload == {
        "phase": MODELS_LISTED,
        "runtime": "claude-code",
        "models": ["opus", "sonnet", "claude-fable-5-1"],
    }
    assert turn.wait().final_output == "done"


def test_claude_on_a_model_connection_sends_no_initialize(tmp_path) -> None:
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    process.feed = _turn_lines({"type": "result", "subtype": "success"})

    session.ensure_started(model="opus", reasoning_effort=None)

    assert process.sent == []
    assert session.take_listed_models() is None


def test_an_acp_session_with_no_model_option_offers_the_models_it_lists() -> None:
    result = {
        "sessionId": "s",
        "models": {
            "currentModelId": "muse-wonder-1.0",
            "availableModels": [
                {"modelId": "muse-wonder-1.0", "name": "Wonder"},
                {"modelId": "muse-ember-1.0", "name": "Ember"},
                "odd",
            ],
        },
    }
    assert _offered_models(result) == ["muse-wonder-1.0", "muse-ember-1.0"]
    grouped = {
        "configOptions": [
            {
                "id": "model",
                "category": "model",
                "options": [
                    {"group": "Gemini", "options": [{"value": "gemini-4-neon", "name": "Neon"}]},
                    {"value": "gemini-4-hydrogen", "name": "Hydrogen"},
                ],
            }
        ],
        "models": {"availableModels": [{"modelId": "ignored"}]},
    }
    assert _offered_models(grouped) == ["gemini-4-neon", "gemini-4-hydrogen"]
    assert _offered_models({}) == []


def test_a_model_the_sign_in_refuses_still_leaves_the_models_it_listed(tmp_path) -> None:
    """No turn starts to report them, so the failed start carries them instead."""
    from tests.unit.test_acp_antigravity import _opened, _session as antigravity_session
    from tests.unit.test_acp_session import _AcpProcess, _answer

    from cloud_agent_host.drivers import DriverError

    process = _AcpProcess(
        *_opened(current="gemini-4-neon"),
        _answer("session-set_model-3", error={"code": -32602, "message": "unknown model"}),
    )
    session, _ = antigravity_session(process, tmp_path)

    with pytest.raises(DriverError):
        session.ensure_started(model="gemini-4-carbon", reasoning_effort=None)

    assert session.listed_models == ("gemini-4-hydrogen", "gemini-4-neon")


def test_a_failed_start_sends_the_models_its_cli_listed_and_the_client_reads_them() -> None:
    from cloud_agent_host.drivers import DriverError
    from cloud_agent_host.manager_api.context import supervisor_error
    from cloud_agent_shared.contract.manager_start import ModelsListed

    refused = DriverError("Antigravity refused the model: unknown model")
    assert supervisor_error(refused).headers is None
    refused.listed_models = ("gemini-4-hydrogen", "gemini-4-neon")
    answer = supervisor_error(refused)
    assert answer.status_code == 503
    assert answer.headers == {"X-Sandbox-Listed-Models": "gemini-4-hydrogen,gemini-4-neon"}

    sent = httpx.Response(503, headers=answer.headers, json={"detail": "refused"})
    read = ModelsListed.read(sent.headers)
    assert read is not None and read.listed_models == ("gemini-4-hydrogen", "gemini-4-neon")
    none = ModelsListed.read(httpx.Response(503).headers)
    assert none is not None and none.listed_models == ()


def test_the_worker_reports_the_models_a_failed_start_carried_before_failing(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.resident.resident_launch_config import resident_launch
    from cloud_agent_host.sandbox_manager_client import SandboxManagerError
    from cloud_agent_host.turn import shared_live_attempt
    from cloud_agent_host.turn.startup_stages import StartupStages
    from cloud_agent_shared.contract.manager_start import (
        AGENT_NOT_STARTED,
        ModelsListed,
        SharedResidentLaunchConfig,
    )
    from cloud_agent_shared.model_connections import ModelConnectionAccess

    access = ModelConnectionAccess(
        connection_id="sub_antigravity",
        revision=1,
        base_url="https://cloudcode-pa.googleapis.com",
        protocol="chat_completions",
        subscription=True,
    )
    job = ClaimedJob(
        job_id="ajob_1",
        thread_id="athr_1",
        attempt_id=7,
        attempt_no=1,
        repo="o/n",
        base_sha="a" * 40,
        task_prompt="do it",
        runtime="antigravity",
        model="gemini-4-carbon",
        worker_token="ajt.a.b",
        model_connection=access,
    )
    launch = resident_launch(
        "athr_1",
        SharedResidentLaunchConfig(
            runtime_id="antigravity", model="gemini-4-carbon", slot_id=1, **access.launch_fields()
        ),
    )
    supervisor = Mock()
    supervisor.ensure_shared_resident.side_effect = SandboxManagerError(
        503,
        "Antigravity refused the model",
        refusal=AGENT_NOT_STARTED,
        facts=ModelsListed(listed_models=("gemini-4-hydrogen",)),
    )
    told: list[tuple[Any, Any]] = []
    control = SimpleNamespace(
        establish_shared_residency=lambda **_: {"generation": 4, "credential": ""},
        add_secrets=lambda _secrets: None,
        append_event=lambda event, *, news=None: told.append((event, news)),
    )
    monkeypatch.setattr(shared_live_attempt, "require_residency_connection", lambda *_: None)
    attempt = SimpleNamespace(
        job=job,
        control=control,
        _ask=lambda _operation, call: call(),
        measurement=None,
        startup=StartupStages(),
        spec=SimpleNamespace(sandbox_id="asbx_1"),
        _acquired=lambda: (supervisor, "lease"),
        _chat_is_gone=lambda _exc: False,
    )

    with pytest.raises(SandboxManagerError):
        shared_live_attempt._SharedLiveAttempt._open_resident(attempt, launch)  # type: ignore[arg-type]

    listed = {"runtime": "antigravity", "models": ["gemini-4-hydrogen"]}
    ((event, news),) = told
    assert (event.event_type, event.payload) == (LIFECYCLE, {"phase": MODELS_LISTED, **listed})
    assert news == {"listed_models": listed}
