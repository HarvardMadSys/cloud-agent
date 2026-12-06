"""Antigravity's live session: the ACP session Grok Build uses, on Antigravity's own terms.

What differs from Grok Build (``test_acp_session``) is tested here: how the
member's ``agy acp`` is started, with its state dir the member's login dir;
that only its owner's Google sign-in may run it; that the platform's
instructions reach its system prompt on every process of the chat; and that
the turn's model, which its argv cannot name, is selected in the session.
"""

from __future__ import annotations

import pytest
from tests.unit.test_acp_session import _AcpProcess, _answer, _initialized, _text

from cloud_agent_host.drivers import DriverError, LaunchContext, TurnInput
from cloud_agent_host.runtimes.acp.session import AcpSession
from cloud_agent_host.runtimes.base import RuntimeConnectionUnsupportedError, SubscriptionBaseUrl
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_shared.runtime_catalog import runtime_forks
from cloud_agent_shared.subscriptions import ANTIGRAVITY_SUBSCRIPTION, SIGN_IN_REQUIRED

_HOME = "/home/agent-member-1/.antigravity-members/home"
_LOGIN = "/run/agent-members/1/logins/chat"
_RULES = "Work in /workspace. Never push to main."
_MODEL = "gemini-4-hydrogen-high"
_META = {"antigravity": {"systemPrompt": {"append": _RULES}}}
_CAPABILITIES = {"loadSession": True, "sessionCapabilities": {"resume": {}, "load": {}}}


def _session(
    process: _AcpProcess,
    tmp_path,
    *,
    resume: str | None = None,
    rules: str = _RULES,
    base_url: str = SubscriptionBaseUrl("https://cloudcode-pa.googleapis.com"),
    login: str | None = _LOGIN,
) -> tuple[AcpSession, list[tuple[list[str], dict[str, str]]]]:
    spawned: list[tuple[list[str], dict[str, str]]] = []

    def spawn_live(argv, env):
        spawned.append((argv, env))
        return process

    context = LaunchContext(
        workdir="/workspace",
        model_base_url=base_url,
        credential="",
        provides_isolation=True,
        state_dir=str(tmp_path),
        spawn_live=spawn_live,
        member_config_dir=_HOME,
        platform_instructions=rules,
        member_login_dir=login,
    )
    driver = get_driver("antigravity")
    session = (
        driver.launch_resident_live(context, session_id=resume)
        if resume
        else driver.launch_live(context)
    )
    assert isinstance(session, AcpSession)
    return session, spawned


def _models(current: str) -> dict:
    return {
        "currentModelId": current,
        "availableModels": [
            {"modelId": _MODEL, "name": "Gemini 4 Hydrogen (High)"},
            {"modelId": "gemini-4-neon-medium", "name": "Gemini 4 Neon (Medium)"},
        ],
    }


def _opened(current: str = _MODEL) -> tuple[dict, dict]:
    """A fresh session's handshake: Antigravity lists its models, not a model option."""
    return (
        _initialized(**_CAPABILITIES),
        _answer("session-new-2", {"sessionId": "sess-1", "models": _models(current)}),
    )


def _prompts(process: _AcpProcess) -> list[list[dict]]:
    return [m["params"]["prompt"] for m in process.sent if m.get("method") == "session/prompt"]


def test_antigravity_keeps_its_state_in_the_members_login_dir(tmp_path) -> None:
    process = _AcpProcess(*_opened(), _answer("prompt-3", {"stopReason": "end_turn"}))
    session, spawned = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    ((argv, env),) = spawned
    assert argv == [
        "agy",
        "acp",
        "--dangerously-skip-permissions",
        "--disable-telemetry",
        "--gemini-dir",
        _LOGIN,
    ]
    # Its conversations are linked into the chat's own data home; its token
    # and settings stay in the login dir, on tmpfs. It replaces no binary.
    assert env == {"XDG_DATA_HOME": _HOME, "AGY_CLI_DISABLE_AUTO_UPDATE": "true"}
    assert ANTIGRAVITY_SUBSCRIPTION.session_dirs == (
        "antigravity-cli/conversations",
        "antigravity-cli/brain",
        "antigravity-cli/implicit",
    )
    assert not runtime_forks("antigravity")


def test_a_new_chat_adds_the_platforms_rules_to_its_system_prompt(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _answer("prompt-3", {"stopReason": "end_turn"}),
        _answer("prompt-4", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="run the tests", model=_MODEL)).wait()
    session.start_turn(TurnInput(prompt="and again", model=_MODEL)).wait()

    new = process.sent[1]
    assert new["method"] == "session/new"
    assert new["params"] == {"cwd": "/workspace", "mcpServers": [], "_meta": _META}
    # Not in a prompt: the system prompt carries them.
    assert _prompts(process) == [[_text("run the tests")], [_text("and again")]]


def test_a_resumed_session_is_given_the_rules_again(tmp_path) -> None:
    """Antigravity builds its system prompt in each process, so a resumed one is told too."""
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-resume-2", {"models": _models(_MODEL)}),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    session.start_turn(TurnInput(prompt="go on", model=_MODEL)).wait()

    assert process.methods() == ["initialize", "session/resume", "session/prompt"]
    resumed = process.sent[1]["params"]
    assert resumed == {
        "cwd": "/workspace",
        "mcpServers": [],
        "_meta": _META,
        "sessionId": "sess-prev",
    }
    assert _prompts(process) == [[_text("go on")]]


def test_the_turns_model_is_selected_in_the_session(tmp_path) -> None:
    """``agy acp`` takes no model: a session running another one is moved to the turn's."""
    process = _AcpProcess(
        *_opened(current="gemini-4-neon-medium"),
        _answer("session-set_model-3", {}),
        _answer("prompt-4", {"stopReason": "end_turn"}),
    )
    session, spawned = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert "--model" not in spawned[0][0]
    assert process.methods() == ["initialize", "session/new", "session/set_model", "session/prompt"]
    assert process.sent[2]["params"] == {"sessionId": "sess-1", "modelId": _MODEL}


def test_a_session_already_on_the_turns_model_is_left_on_it(tmp_path) -> None:
    process = _AcpProcess(*_opened(), _answer("prompt-3", {"stopReason": "end_turn"}))
    session, _ = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert process.methods() == ["initialize", "session/new", "session/prompt"]


def test_a_model_antigravity_refuses_fails_the_turn_with_its_reason(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(current="gemini-4-neon-medium"),
        _answer("session-set_model-3", error={"code": -32602, "message": "unknown model"}),
    )
    session, _ = _session(process, tmp_path)

    with pytest.raises(DriverError, match="Antigravity refused the model: unknown model"):
        session.ensure_started(model=_MODEL, reasoning_effort=None)


def test_a_session_antigravity_no_longer_has_is_never_replaced_by_a_new_one(tmp_path) -> None:
    """The chat's context is its session: losing it fails the turn, and starts nothing new."""
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-resume-2", error={"code": -32002, "message": "session not found"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    with pytest.raises(DriverError, match="Antigravity refused session/resume"):
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    assert process.methods() == ["initialize", "session/resume"]


def test_antigravity_needs_its_members_login_dir(tmp_path) -> None:
    process = _AcpProcess()
    session, spawned = _session(process, tmp_path, login=None)

    with pytest.raises(RuntimeConnectionUnsupportedError, match="needs its member's login dir"):
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    assert spawned == []


def test_antigravity_runs_only_on_its_owners_google_sign_in(tmp_path) -> None:
    process = _AcpProcess()
    session, spawned = _session(process, tmp_path, base_url="https://gateway.example/v1")

    with pytest.raises(
        RuntimeConnectionUnsupportedError,
        match="Antigravity runs only on its owner's own Google sign-in",
    ):
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    assert spawned == []


def test_a_member_nobody_signed_in_asks_its_owner_to_sign_in(tmp_path) -> None:
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-new-2", error={"code": -32000, "message": "Authentication required"}),
    )
    session, _ = _session(process, tmp_path)

    with pytest.raises(SubscriptionSignInRequired) as refused:
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    message = str(refused.value)
    assert message.startswith("Antigravity is not signed in to Google in this chat.")
    assert message.endswith(f"({SIGN_IN_REQUIRED})")
    assert refused.value.vendor is ANTIGRAVITY_SUBSCRIPTION
