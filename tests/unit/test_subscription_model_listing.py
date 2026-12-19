"""The models an owner's own sign-in offers, as each subscription CLI lists them at its start.

Over the fake resident process of ``test_live_sessions``: what the session
asks its CLI, what it reads from the answer, and the one ``lifecycle`` event
the turn after reports it in. A launch on a model connection asks nothing.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from tests.unit.test_live_sessions import _live, _LiveProcess, _turn_lines

from cloud_agent_host.drivers import TURN_STARTED, TurnInput
from cloud_agent_host.runtimes import LIFECYCLE, ClaudeCodeRuntime, CodexRuntime
from cloud_agent_host.runtimes.acp.session import _offered_models
from cloud_agent_host.runtimes.base import SubscriptionBaseUrl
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
    context, _ = _live(process, tmp_path)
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
