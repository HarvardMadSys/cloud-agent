"""What a run that fails tells its chat's owner, and what only this host's log says."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from tests.unit.test_agent_runner import (
    _probe_then_replace,
    _run_shared_boundary_case,
    _status_error,
)

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_host.session_lifecycle import OWNER_READABLE_HEADER
from cloud_agent_host.source_preparation import (
    CheckoutTooLarge,
    RepositoryNotFetched,
    WorkspaceDamaged,
    WorktreeError,
)
from cloud_agent_host.turn.run_failure import (
    AGENT_NOT_STARTED,
    SANDBOX_NOT_PREPARED,
    UNEXPECTED,
    log_hidden_cause,
    owner_text,
)
from cloud_agent_shared.contract.manager_members import SETTLE
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.errors import SourceRefused
from cloud_agent_shared.secret_redaction import SecretRedactor

_TOKEN = "saved-value-0123456789"
_DOCKER = f"docker: Cannot connect to tcp://build-7.internal:2376\nTOKEN={_TOKEN}"

_EVENT = "run_failure_cause"

#: Where each startup call fails, and what the owner reads for it.
_STAGES = {
    "acquire_shared": SANDBOX_NOT_PREPARED,
    "prepare_environment": SANDBOX_NOT_PREPARED,
    "ensure_shared_resident": AGENT_NOT_STARTED,
}


def _causes(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if getattr(r, "event", None) == _EVENT]


def _failed_run(
    monkeypatch: pytest.MonkeyPatch, call: str, error: Exception, **case: Any
) -> tuple[str, Any]:
    """Fail one call to the sandbox manager; the run's recorded reason and its control plane."""

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        control.redactor = SecretRedactor({"TOKEN": _TOKEN})

        def fail(*args: Any, **_kwargs: Any) -> dict[str, Any]:
            # Of the member's steps the settlement fails, the one after the prompt.
            if call == "send_step" and args[0] is not SETTLE:
                return {}
            raise error

        getattr(supervisor, call).side_effect = fail
        if call == "ensure_shared_resident":
            # The live process refuses the probe, so a new one is started.
            _probe_then_replace(control, supervisor, residency={})

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, case.pop("frame", None), "claude-code", configure=configure, **case
    )
    assert result == 2
    state, detail = finish.call_args.args[:2]
    assert state == "failed"
    return detail, control


def _changes(call: str) -> dict[str, Any]:
    if call != "prepare_environment":
        return {}
    return {"job_changes": {"environment": BoundEnvironment(binding_id="b", setup_script="x")}}


@pytest.mark.parametrize("call", sorted(_STAGES))
def test_a_startup_failure_reaches_the_owner_as_a_fixed_reason(monkeypatch, caplog, call):
    detail, control = _failed_run(
        monkeypatch, call, SandboxManagerError(503, _DOCKER), **_changes(call)
    )

    assert detail == _STAGES[call]
    reported = [
        event.args[0].payload
        for event in control.append_event.call_args_list
        if event.args[0].event_type == "error"
    ]
    assert reported == [{"text": detail}]
    assert control.abandon_chat_sandbox.call_args.kwargs["detail"] == detail
    (cause,) = _causes(caplog)
    assert cause.endswith(
        "SandboxManagerError: 'docker: Cannot connect to tcp://build-7.internal:2376"
        "\\nTOKEN=[secret:TOKEN]'"
    )
    assert _TOKEN not in caplog.text


@pytest.mark.parametrize("call", sorted(_STAGES))
def test_a_reason_written_for_the_owner_is_recorded_whole(monkeypatch, caplog, call):
    said = "Grok Build is not signed in to Grok in this chat. (subscription_sign_in_required)"

    detail, _control = _failed_run(
        monkeypatch, call, SandboxManagerError(503, said, owner_readable=True), **_changes(call)
    )

    assert detail == said
    assert _causes(caplog) == []


@pytest.mark.parametrize("error", [RuntimeError(_DOCKER), SandboxError(_DOCKER)])
def test_a_failure_after_the_prompt_quotes_nothing(monkeypatch, caplog, error):
    """The response may have finished, so the reason does not say that it did not start."""
    done = {"kind": "result", "status": "completed", "native_turn_settled": True}

    detail, control = _failed_run(monkeypatch, "send_step", error, frame=done)

    assert detail == UNEXPECTED
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is True
    assert len(_causes(caplog)) == 1


def test_an_unexpected_error_before_the_prompt_quotes_nothing(monkeypatch, caplog):
    detail, _control = _failed_run(monkeypatch, "acquire_shared", OSError(_DOCKER))

    assert detail == UNEXPECTED
    assert len(_causes(caplog)) == 1


@pytest.mark.parametrize(
    ("error", "told"),
    [
        (RetainedChatLost("the container is gone"), "the container is gone"),
        (SourceRefused("over the limit"), "over the limit"),
        (CheckoutTooLarge("too large"), "too large"),
        (RepositoryNotFetched("could not fetch o/n@HEAD"), "could not fetch o/n@HEAD"),
        (
            WorkspaceDamaged("o/n", "it cannot read a file", "Repair it."),
            "Your message did not reach the agent, because Git cannot use the repository o/n: it "
            "cannot read a file. The files were left as they are. Repair it. Then send "
            "the message again, or start a new task.",
        ),
        (SandboxManagerError(410, "gone", owner_readable=True), "gone"),
        (SandboxManagerError(410, "gone"), None),
        (SandboxError("docker"), None),
        (WorktreeError("git"), None),
        (DriverError("stderr"), None),
        (_status_error(500), None),
        (ValueError("value"), None),
    ],
)
def test_only_errors_written_for_the_owner_keep_their_text(error, told):
    assert owner_text(error) == told


def test_what_git_said_of_a_failed_fetch_is_logged(caplog):
    error = RepositoryNotFetched("could not fetch o/n@HEAD")
    error.__cause__ = WorktreeError(f"fatal: https://x:{_TOKEN}@git.internal/o/n not found")

    log_hidden_cause(
        error, stage="checkout", job_id="ajob_1", redactor=SecretRedactor({"TOKEN": _TOKEN})
    )

    assert _causes(caplog) == [
        "run failed: stage=checkout job_id=ajob_1 WorktreeError: "
        "'fatal: https://x:[secret:TOKEN]@git.internal/o/n not found'"
    ]


@pytest.mark.parametrize(
    ("headers", "readable"),
    [({OWNER_READABLE_HEADER: "1"}, True), ({OWNER_READABLE_HEADER: "0"}, False), ({}, False)],
)
def test_the_runner_reads_the_mark_on_every_answer_of_a_turn(headers, readable):
    """An answer without the mark, such as another version's, is kept from the owner."""
    client = SandboxManagerClient("http://manager", "secret")
    client._client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (
                httpx.Response(200, json={})
                if request.url.path == "/health"
                else httpx.Response(503, json={"detail": "said"}, headers=headers)
            )
        )
    )
    calls = [
        lambda: client.interrupt_shared("athr_1", token="t"),
        lambda: client.prepare_environment("athr_1", BoundEnvironment(binding_id="b")),
        lambda: client.start_shared_turn(
            "athr_1",
            token="t",
            prompt="p",
            model=None,
            reasoning_effort=None,
            read_timeout_s=1.0,
        ),
    ]
    try:
        for call in calls:
            with pytest.raises(SandboxManagerError) as refused:
                call()
            assert (refused.value.message, refused.value.owner_readable) == ("said", readable)
    finally:
        client.close()
