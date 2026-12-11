"""Muse Code's live session: the ACP session Grok Build uses, on Muse's own terms.

What differs from Grok Build (``test_acp_session``) is tested here: how the
member's ``muse acp`` is started, that only its owner's Meta sign-in may run
it, and that the platform's instructions, which Muse Code does not read from
``session/new``, go ahead of the first prompt of a new session and of no other.
"""

from __future__ import annotations

import pytest
from tests.unit.test_acp_session import _AcpProcess, _answer, _initialized, _text, _update

from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes.acp.session import AcpSession
from cloud_agent_host.runtimes.base import RuntimeConnectionUnsupportedError, SubscriptionBaseUrl
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_shared.runtime_catalog import runtime_forks
from cloud_agent_shared.subscriptions import MUSE_SUBSCRIPTION, SIGN_IN_REQUIRED

_HOME = "/home/agent-member-1/.muse-members/home"
_RULES = "Work in /workspace. Never push to main."
_MODEL = "muse-spark-1.3"


def _session(
    process: _AcpProcess,
    tmp_path,
    *,
    resume: str | None = None,
    rules: str = _RULES,
    base_url: str = SubscriptionBaseUrl("https://api.meta.ai"),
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
    )
    driver = get_driver("muse")
    session = (
        driver.launch_resident_live(context, session_id=resume)
        if resume
        else driver.launch_live(context)
    )
    assert isinstance(session, AcpSession)
    return session, spawned


def _opened(session_id: str = "sess-1") -> tuple[dict, dict]:
    """A fresh session's handshake; Muse lists no model option to change."""
    return (
        _initialized(loadSession=True, sessionCapabilities={"resume": {}}),
        _answer("session-new-2", {"sessionId": session_id}),
    )


def _prompts(process: _AcpProcess) -> list[list[dict]]:
    return [m["params"]["prompt"] for m in process.sent if m.get("method") == "session/prompt"]


def test_muse_runs_its_own_acp_agent_on_the_members_home(tmp_path) -> None:
    process = _AcpProcess(*_opened(), _answer("prompt-3", {"stopReason": "end_turn"}))
    session, spawned = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    ((argv, env),) = spawned
    assert argv == [
        "muse",
        "acp",
        "--provider",
        "meta",
        "--model",
        _MODEL,
        "--disable-sandbox",
        "--disable-request-user-input",
    ]
    # Its sessions in the chat's own home; its login is the member's, set
    # by the member's launch (``login_dir_env``), never by the session.
    assert env == {"XDG_DATA_HOME": _HOME}
    assert "--trust-workspace" not in argv
    assert not runtime_forks("muse")


def test_a_new_chat_puts_the_platforms_rules_ahead_of_its_first_prompt_only(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _update("agent_message_chunk", messageId="m1", content=_text("Hello.")),
        _answer("prompt-3", {"stopReason": "end_turn"}),
        _answer("prompt-4", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    first = session.start_turn(TurnInput(prompt="run the tests", model=_MODEL)).wait()
    session.start_turn(TurnInput(prompt="and again", model=_MODEL)).wait()

    assert first.final_output == "Hello."
    new = process.sent[1]
    assert new["method"] == "session/new"
    # Muse Code reads no rules from session/new, so none are sent there.
    assert new["params"] == {"cwd": "/workspace", "mcpServers": []}
    assert _prompts(process) == [
        [_text(_RULES), _text("run the tests")],
        [_text("and again")],
    ]


def test_a_resumed_session_already_holds_the_rules(tmp_path) -> None:
    process = _AcpProcess(
        _initialized(loadSession=True, sessionCapabilities={"resume": {}}),
        _answer("session-resume-2", {}),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    session.start_turn(TurnInput(prompt="go on", model=_MODEL)).wait()

    assert process.methods() == ["initialize", "session/resume", "session/prompt"]
    assert _prompts(process) == [[_text("go on")]]


def test_a_chat_without_instructions_prompts_with_its_message_alone(tmp_path) -> None:
    process = _AcpProcess(*_opened(), _answer("prompt-3", {"stopReason": "end_turn"}))
    session, _ = _session(process, tmp_path, rules="")

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert _prompts(process) == [[_text("hi")]]


def test_muse_runs_only_on_its_owners_meta_sign_in(tmp_path) -> None:
    process = _AcpProcess()
    session, spawned = _session(process, tmp_path, base_url="https://gateway.example/v1")

    with pytest.raises(
        RuntimeConnectionUnsupportedError,
        match="Muse Code runs only on its owner's own Meta sign-in",
    ):
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    assert spawned == []


def test_a_member_nobody_signed_in_asks_its_owner_to_sign_in(tmp_path) -> None:
    process = _AcpProcess(
        _initialized(loadSession=True),
        _answer(
            "session-new-2",
            error={"code": -32000, "message": "log in to Muse before opening a session"},
        ),
    )
    session, _ = _session(process, tmp_path)

    with pytest.raises(SubscriptionSignInRequired) as refused:
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    message = str(refused.value)
    assert message.startswith("Muse Code is not signed in to Meta in this chat.")
    assert message.endswith(f"({SIGN_IN_REQUIRED})")
    assert refused.value.vendor is MUSE_SUBSCRIPTION
