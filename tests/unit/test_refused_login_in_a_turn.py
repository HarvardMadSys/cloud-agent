"""A turn that ends because the vendor refused its owner's login offers the sign-in.

The lines are what the pinned Codex 0.174.0 and Claude Code 2.1.337 print against a stand-in for
the vendor. Grok Build and Muse Code answer the prompt itself (:mod:`tests.unit.test_acp_session`).
"""

from __future__ import annotations

import queue
import re
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from tests.unit.test_agent_runner import _run_shared_boundary_case
from tests.unit.test_claude_turn_settlement import _ResidentProcess
from tests.unit.test_live_sessions import _live, _LiveProcess, _turn_lines
from tests.unit.test_sign_in_wait import _ON_A_PLAN

from cloud_agent.domain.turn_failures import FAILURE_PATTERNS
from cloud_agent_host.cli_connection import SubscriptionBaseUrl
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes.claude.adapter import ClaudeCodeRuntime
from cloud_agent_host.runtimes.codex.adapter import CodexRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.turn import shared_live_attempt, turn_stream
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.subscriptions import SIGN_IN_REQUIRED

_CODEX_SAID = (
    "Your access token could not be refreshed because your refresh token was already used. "
    "Please log out and sign in again."
)
_CLAUDE_SAID = "Failed to authenticate: OAuth session expired and could not be refreshed"


def _on_a_plan(context: Any, origin: str, *, kept: bool = False) -> Any:
    return replace(
        context,
        model_base_url=SubscriptionBaseUrl(origin),
        credential="",
        member_config_dir="/member-home",
        member_login_dir="/member-login",
        keeps_sign_in=kept,
    )


def _codex_error(tmp_path, *lines: dict[str, Any], plan: bool = True, kept: bool = False) -> str:
    process = _LiveProcess()
    context, _spawned = _live(process, tmp_path, "codex")
    if plan:
        context = _on_a_plan(context, "https://chatgpt.com", kept=kept)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        *([{"id": "models-2", "result": {"data": []}}] if plan else []),
        {"id": f"thread-{2 + plan}", "result": {"thread": {"id": "thread-a"}}},
        {"id": f"turn-{3 + plan}", "result": {"turn": {"id": "turn-a"}}},
        *lines,
    )
    turn = driver_for(CodexRuntime()).launch_live(context).start_turn(TurnInput("hi", model="m"))
    errors = [event.payload["text"] for event in turn.iter_events() if event.event_type == "error"]
    assert len(errors) <= 1
    return errors[0] if errors else ""


def _codex_fails(message: str, kind: Any, **params: Any) -> list[dict[str, Any]]:
    error = {"message": message, "codexErrorInfo": kind, "additionalDetails": None}
    return [
        {"method": "error", "params": {"error": error, "willRetry": False, **params}},
        {
            "method": "turn/completed",
            "params": {"turn": {"id": "turn-a", "status": "failed", "error": error}},
        },
    ]


@pytest.mark.parametrize("kept", [False, True])
def test_codex_whose_login_is_refused_offers_the_sign_in(tmp_path, kept) -> None:
    text = _codex_error(tmp_path, *_codex_fails(_CODEX_SAID, "unauthorized"), kept=kept)
    assert text.startswith("ChatGPT did not accept the sign-in that Codex uses")
    # The login may be good and what renews it away, so the owner reads Codex's own words too.
    assert _CODEX_SAID in text and "Send your message again. If this goes on, open" in text
    assert text.endswith(f"({SIGN_IN_REQUIRED})")
    # What the owner reads about their other chats depends on the deployment.
    assert ("Your other chats then start signed in too." in text) is kept


def test_codex_error_of_another_kind_keeps_its_own_text(tmp_path) -> None:
    """The text says the same, and what counts is the kind."""
    assert _codex_error(tmp_path, *_codex_fails(_CODEX_SAID, "other")) == _CODEX_SAID


def test_codex_on_a_model_connection_offers_no_sign_in(tmp_path) -> None:
    refused = _codex_fails("Your key was refused", "unauthorized")
    assert _codex_error(tmp_path, *refused, plan=False) == "Your key was refused"


def test_a_tool_that_answers_401_to_codex_offers_no_sign_in(tmp_path) -> None:
    call = {
        "type": "mcpToolCall",
        "id": "call-1",
        "server": "session",
        "tool": "read",
        "status": "failed",
        "error": {"message": "401 Unauthorized"},
    }
    lines = [
        {"method": "item/completed", "params": {"item": call}},
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "completed"}}},
    ]
    assert _codex_error(tmp_path, *lines) == ""


def _claude_error(tmp_path, *lines: dict[str, Any], plan: bool = True) -> str:
    process = _ResidentProcess()
    context, _spawned = _live(process, tmp_path)  # type: ignore[arg-type]
    if plan:
        context = _on_a_plan(context, "https://api.anthropic.com")
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    try:
        turn = session.start_turn(TurnInput("hi", model="m"))
        process.emit(*lines)
        events = list(turn.iter_events())
    finally:
        session.close()
    errors = [event.payload["text"] for event in events if event.event_type == "error"]
    assert len(errors) <= 1
    return errors[0] if errors else ""


def _claude_says(text: str, **fields: Any) -> dict[str, Any]:
    message = {"role": "assistant", "content": [{"type": "text", "text": text}]}
    return {"type": "assistant", "message": message, "is_api_error_message": True, **fields}


def _claude_result(text: str, *, failed: bool, status: int | None = None) -> dict[str, Any]:
    return {
        "type": "result",
        "subtype": "success",
        "is_error": failed,
        "api_error_status": status,
        "result": text,
    }


@pytest.mark.parametrize(
    ("said", "fields", "over"),
    [
        # What it says when its vendor answers that the login cannot be renewed.
        (_CLAUDE_SAID, {}, True),
        (
            "Failed to authenticate. API Error: 401 OAuth token has expired.",
            # The same when the vendor's service that renews it is away.
            {"api_error_status": 401, "api_error_type": "authentication_error"},
            False,
        ),
        (
            "Failed to authenticate: OAuth token revoked. Please log in again.",
            {
                "api_error_status": 403,
                "api_error": "token_revoked",
                "api_error_type": "permission_error",
            },
            True,
        ),
    ],
    ids=["not-renewed", "401", "revoked"],
)
def test_claude_whose_login_is_refused_offers_the_sign_in(tmp_path, said, fields, over) -> None:
    text = _claude_error(
        tmp_path,
        _claude_says(said, error="authentication_failed", **fields),
        _claude_result(said, failed=True, status=fields.get("api_error_status")),
    )
    assert text.startswith("Claude did not accept the sign-in that Claude Code uses")
    assert said in text and text.endswith(f"({SIGN_IN_REQUIRED})")
    # Sending the message again does not help a login that is over.
    assert ("If this goes on" in text) is not over
    assert ("Open this chat's Terminal tab" in text) is over


@pytest.mark.parametrize(
    ("reason", "kind"),
    [
        ("Request not allowed", "forbidden"),
        ("Your account does not have permission to use this resource", "permission_error"),
        ("Your plan does not have access to model claude-opus-5-6", "permission_error"),
        ("Your subscription has lapsed", "billing_error"),
        # A proxy's page, which names no kind.
        ("Forbidden", None),
    ],
)
def test_claude_refused_for_another_reason_than_the_login_says_it(tmp_path, reason, kind) -> None:
    """Claude calls every 403 a failed authentication; signing in again would not help."""
    said = f"Failed to authenticate. API Error: 403 {reason}"
    fields = {"api_error_status": 403, **({"api_error_type": kind} if kind else {})}
    lines = [
        _claude_says(said, error="authentication_failed", **fields),
        _claude_result(said, failed=True, status=403),
    ]
    assert _claude_error(tmp_path, *lines) == said


@pytest.mark.parametrize("fields", [{}, {"error": "rate_limit"}], ids=["no-kind", "another"])
def test_claude_error_of_another_kind_keeps_its_own_text(tmp_path, fields) -> None:
    lines = [_claude_says(_CLAUDE_SAID, **fields), _claude_result(_CLAUDE_SAID, failed=True)]
    assert _claude_error(tmp_path, *lines) == _CLAUDE_SAID


def test_claude_whose_subagent_was_refused_fails_for_its_own_reason(tmp_path) -> None:
    refused = _claude_says("no", error="authentication_failed", parent_tool_use_id="toolu_1")
    lines = [refused, _claude_result("The disk is full", failed=True)]
    assert _claude_error(tmp_path, *lines) == "The disk is full"


def test_claude_that_went_on_after_a_refusal_fails_for_its_own_reason(tmp_path) -> None:
    lines = [
        _claude_says("no", error="authentication_failed"),
        _claude_says("Signed in again, I go on."),
        _claude_result("The disk is full", failed=True),
    ]
    assert _claude_error(tmp_path, *lines) == "The disk is full"


def test_claude_on_a_model_connection_offers_no_sign_in(tmp_path) -> None:
    lines = [
        _claude_says("Invalid API key", error="authentication_failed"),
        _claude_result("Invalid API key", failed=True),
    ]
    assert SIGN_IN_REQUIRED not in _claude_error(tmp_path, *lines, plan=False)


class _Frames:
    def __init__(self, *frames: dict[str, Any]) -> None:
        self.frames = [*frames, None]

    def get(self, timeout: float) -> Any:
        if not self.frames:
            raise queue.Empty
        return self.frames.pop(0)


def test_the_failed_turn_carries_the_mark_that_the_page_and_admin_read(
    tmp_path, monkeypatch
) -> None:
    # However much Codex says, the mark at the end stays.
    text = _codex_error(tmp_path, *_codex_fails(_CODEX_SAID * 10, "unauthorized"))
    relay = turn_stream._TurnRelay(
        control=Mock(redactor=SecretRedactor({}), lease_lost=False),
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False),  # type: ignore[arg-type]
        interrupter=Mock(),
        timeout_s=60,
    )
    frames = _Frames(
        {"kind": "event", "event_type": "error", "payload": {"text": text}},
        {"kind": "result", "status": "failed", "exit_code": 1, "native_turn_settled": True},
    )
    outcome = relay.run(frames, SimpleNamespace(lease_lost=False))  # type: ignore[arg-type]
    monkeypatch.setattr(shared_live_attempt, "require_residency_connection", lambda *_: None)

    def configure(_control: Any, _supervisor: Any, _finish: Any) -> None:
        monkeypatch.setattr(
            shared_live_attempt, "_stream_shared_agent_turn", lambda **_kwargs: outcome
        )

    _result, _control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "codex",
        configure=configure,
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=90),
        job_changes=_ON_A_PLAN,
    )
    state, detail = finish.call_args.args[:2]
    assert state == "failed"
    assert detail == text
    assert next(name for name, pattern in FAILURE_PATTERNS if re.search(pattern, detail)) == (
        "sign_in_required"
    )
