"""Antigravity's live session: the ACP session Grok Build uses, on Antigravity's own terms."""

from __future__ import annotations

import pytest
from tests.unit.test_acp_session import (
    _AcpProcess,
    _answer,
    _initialized,
    _text,
    _unasked,
    _update,
)

from cloud_agent_host.cli_connection import RuntimeConnectionUnsupportedError, SubscriptionBaseUrl
from cloud_agent_host.driver_errors import AgentChoiceRefused, NativeSessionGone
from cloud_agent_host.drivers import DriverError, LaunchContext, TurnInput
from cloud_agent_host.runtimes.acp.session import AcpSession
from cloud_agent_host.runtimes.base import RuntimeEffortUnsupportedError
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_shared.runtime_catalog import runtime_forks
from cloud_agent_shared.subscriptions import ANTIGRAVITY_SUBSCRIPTION, SIGN_IN_REQUIRED

_HOME = "/home/agent-member-1/.antigravity-members/home"
_LOGIN = "/run/agent-members/1/logins/chat"
_RULES = "Work in /workspace. Never push to main."
_MODEL = "gemini-4-hydrogen"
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
            {"modelId": _MODEL, "name": "Gemini 4 Hydrogen"},
            {"modelId": "gemini-4-neon", "name": "Gemini 4 Neon"},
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
    # A session already on the turn's model is left on it.
    assert process.methods() == ["initialize", "session/new", "session/prompt", "session/prompt"]


def test_a_resumed_session_is_given_the_rules_again(tmp_path) -> None:
    """Antigravity builds its system prompt in each process, so a resumed one is told too."""
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-resume-2", {"models": _models(_MODEL)}),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    session.start_turn(TurnInput(prompt="go on", model=_MODEL)).wait()

    methods = ["initialize", "session/resume", "session/cancel", "session/prompt"]
    assert process.methods() == methods
    resumed = process.sent[1]["params"]
    assert resumed == {
        "cwd": "/workspace",
        "mcpServers": [],
        "_meta": _META,
        "sessionId": "sess-prev",
    }
    assert _prompts(process) == [[_text("go on")]]


def test_what_antigravity_starts_as_it_resumes_is_not_the_answer(tmp_path) -> None:
    """It takes up a command that the end of its last process cut off (1.5.25)."""

    def says(text: str) -> dict:
        return _update("agent_message_chunk", "sess-prev", content=_text(text))

    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-resume-2", {"models": _models(_MODEL)}),
        _unasked(says("I start it again.")),
        says("The answer."),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    turn = session.start_turn(TurnInput(prompt="go on", model=_MODEL))

    assert turn.wait().final_output == "The answer."


def test_the_turns_model_is_selected_in_the_session(tmp_path) -> None:
    """``agy acp`` takes no model: a session running another one is moved to the turn's."""
    process = _AcpProcess(
        *_opened(current="gemini-4-neon"),
        _answer("session-set_model-3", {}),
        _answer("prompt-4", {"stopReason": "end_turn"}),
    )
    session, spawned = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert "--model" not in spawned[0][0]
    assert process.methods() == ["initialize", "session/new", "session/set_model", "session/prompt"]
    assert process.sent[2]["params"] == {"sessionId": "sess-1", "modelId": _MODEL}


def test_a_model_antigravity_refuses_fails_the_turn_with_its_reason(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(current="gemini-4-neon"),
        _answer("session-set_model-3", error={"code": -32602, "message": "unknown model"}),
    )
    session, _ = _session(process, tmp_path)

    with pytest.raises(DriverError, match="Antigravity refused the model: unknown model"):
        session.ensure_started(model=_MODEL, reasoning_effort=None)


#: 1.5.25's answer to a resume, whether the session is gone or its files cannot be read.
_UNREAD = {
    "code": -32603,
    "message": "Failed to read session x; retry, or load it with session/load",
}


def test_a_session_antigravity_no_longer_has_is_never_replaced_by_a_new_one(tmp_path) -> None:
    """The chat's context is its session: losing it fails the turn, and starts nothing new."""
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-resume-2", error=_UNREAD),
        _answer("session-load-3", error={"code": -32002, "message": "Session not found: x"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    with pytest.raises(NativeSessionGone, match="Antigravity no longer has this chat's session"):
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    assert process.methods() == ["initialize", "session/resume", "session/load"]


def test_a_session_antigravity_could_not_read_this_time_is_loaded(tmp_path) -> None:
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-resume-2", error=_UNREAD),
        _answer("session-load-3", {"models": _models(_MODEL)}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    session.ensure_started(model=_MODEL, reasoning_effort=None)

    assert session.runtime.session_id == "sess-prev"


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


# -- the thinking level --------------------------------------------------------

_LEVEL_NAMES = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra"}
_ALL_LEVELS = ("low", "medium", "high", "xhigh")


def _model_choice(current: str) -> dict:
    """The session's model option: Gemini models by their own ids, no level in them."""
    return {
        "id": "model",
        "name": "Model",
        "category": "model",
        "type": "select",
        "currentValue": current,
        "options": [
            {"value": "gemini-4-neon", "name": "Gemini 4 Neon"},
            {"value": "gemini-4-carbon", "name": "Gemini 4 Carbon"},
            {"value": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen"},
        ],
    }


def _level_choice(current: str, levels: tuple[str, ...] = _ALL_LEVELS) -> dict:
    """The session's thinking-level option: the levels the current model offers."""
    return {
        "id": "thought_level",
        "name": "Thinking Level",
        "category": "thought_level",
        "type": "select",
        "currentValue": current,
        "options": [{"value": level, "name": _LEVEL_NAMES[level]} for level in levels],
    }


def _options(model: str, level: str, levels: tuple[str, ...] = _ALL_LEVELS) -> list[dict]:
    return [_model_choice(model), _level_choice(level, levels)]


def _opened_with(
    model: str, level: str, levels: tuple[str, ...] = _ALL_LEVELS
) -> tuple[dict, dict]:
    return (
        _initialized(**_CAPABILITIES),
        _answer(
            "session-new-2",
            {"sessionId": "sess-1", "configOptions": _options(model, level, levels)},
        ),
    )


def test_the_turns_level_is_set_apart_from_its_model(tmp_path) -> None:
    """Model first, then the level among those the newly chosen model offers."""
    process = _AcpProcess(
        *_opened_with("gemini-4-neon", "low"),
        _answer("session-set_config_option-3", {"configOptions": _options(_MODEL, "low")}),
        _answer("session-set_config_option-4", {"configOptions": _options(_MODEL, "high")}),
        _answer("prompt-5", {"stopReason": "end_turn"}),
    )
    session, spawned = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL, reasoning_effort="high")).wait()

    # Nothing in the argv: the level is the session's own option.
    assert spawned[0][0] == [
        "agy",
        "acp",
        "--dangerously-skip-permissions",
        "--disable-telemetry",
        "--gemini-dir",
        _LOGIN,
    ]
    assert process.methods() == [
        "initialize",
        "session/new",
        "session/set_config_option",
        "session/set_config_option",
        "session/prompt",
    ]
    assert process.sent[2]["params"] == {
        "sessionId": "sess-1",
        "configId": "model",
        "value": _MODEL,
    }
    assert process.sent[3]["params"] == {
        "sessionId": "sess-1",
        "configId": "thought_level",
        "value": "high",
    }


def test_a_session_already_at_the_turns_level_is_left_at_it(tmp_path) -> None:
    process = _AcpProcess(
        *_opened_with(_MODEL, "xhigh"), _answer("prompt-3", {"stopReason": "end_turn"})
    )
    session, _ = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL, reasoning_effort="xhigh")).wait()

    assert process.methods() == ["initialize", "session/new", "session/prompt"]


def test_a_turn_at_auto_sets_no_level(tmp_path) -> None:
    """Auto names no level: the session runs at whatever level it has."""
    process = _AcpProcess(
        *_opened_with(_MODEL, "medium"), _answer("prompt-3", {"stopReason": "end_turn"})
    )
    session, _ = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert process.methods() == ["initialize", "session/new", "session/prompt"]


def test_a_level_the_turns_model_does_not_offer_fails_the_turn(tmp_path) -> None:
    """Gemini 4 Carbon offers no Extra: the turn fails rather than run at another level."""
    process = _AcpProcess(
        *_opened_with("gemini-4-neon", "low"),
        _answer(
            "session-set_config_option-3",
            {"configOptions": _options("gemini-4-carbon", "low", ("low", "medium", "high"))},
        ),
    )
    session, _ = _session(process, tmp_path)

    with pytest.raises(
        AgentChoiceRefused,
        match=r"Antigravity offers no xhigh thinking level for gemini-4-carbon "
        r"\(it offers Low, Medium, High\)",
    ):
        session.ensure_started(model="gemini-4-carbon", reasoning_effort="xhigh")

    assert process.methods() == ["initialize", "session/new", "session/set_config_option"]


def test_a_level_antigravity_refuses_fails_the_turn_with_its_reason(tmp_path) -> None:
    refusal = {"code": -32602, "message": 'Thinking level "high" is not offered for model "X"'}
    process = _AcpProcess(
        *_opened_with(_MODEL, "low"),
        _answer("session-set_config_option-3", error=refusal),
    )
    session, _ = _session(process, tmp_path)

    with pytest.raises(
        AgentChoiceRefused, match="Antigravity refused the thinking level: Thinking level"
    ):
        session.ensure_started(model=_MODEL, reasoning_effort="high")


def test_a_session_with_no_thinking_level_fails_a_turn_that_names_one(tmp_path) -> None:
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-new-2", {"sessionId": "sess-1", "configOptions": [_model_choice(_MODEL)]}),
    )
    session, _ = _session(process, tmp_path)

    with pytest.raises(
        AgentChoiceRefused, match="Antigravity offers no thinking level for gemini-4-hydrogen"
    ):
        session.ensure_started(model=_MODEL, reasoning_effort="high")


def test_a_level_is_found_by_its_name_when_its_value_is_another(tmp_path) -> None:
    """Values the platform does not use are matched by the names Antigravity gives its levels."""
    named = _level_choice("lvl-1")
    named["options"] = [
        {"value": f"lvl-{n}", "name": name} for n, name in enumerate(_LEVEL_NAMES.values(), 1)
    ]
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer(
            "session-new-2",
            {"sessionId": "sess-1", "configOptions": [_model_choice(_MODEL), named]},
        ),
        _answer("session-set_config_option-3", {}),
    )
    session, _ = _session(process, tmp_path)

    session.ensure_started(model=_MODEL, reasoning_effort="xhigh")

    assert process.sent[2]["params"] == {
        "sessionId": "sess-1",
        "configId": "thought_level",
        "value": "lvl-4",
    }


def test_antigravity_takes_its_four_levels_and_no_other(tmp_path) -> None:
    process = _AcpProcess()
    session, spawned = _session(process, tmp_path)
    assert session.runtime.definition.reasoning_efforts == _ALL_LEVELS

    with pytest.raises(RuntimeEffortUnsupportedError, match="'max'"):
        session.ensure_started(model=_MODEL, reasoning_effort="max")
    assert spawned == []


def test_a_resumed_session_keeps_its_level_and_takes_another(tmp_path) -> None:
    """``session/resume`` answers the options with the level its session had: 1.5.25 kept it."""
    process = _AcpProcess(
        _initialized(**_CAPABILITIES),
        _answer("session-resume-2", {"configOptions": _options(_MODEL, "high")}),
        _answer("session-set_config_option-3", {"configOptions": _options(_MODEL, "low")}),
        _answer("prompt-4", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    session.start_turn(TurnInput(prompt="hi", model=_MODEL, reasoning_effort="low")).wait()

    assert process.methods() == [
        "initialize",
        "session/resume",
        "session/set_config_option",
        "session/cancel",
        "session/prompt",
    ]
    assert process.sent[2]["params"] == {
        "sessionId": "sess-prev",
        "configId": "thought_level",
        "value": "low",
    }
