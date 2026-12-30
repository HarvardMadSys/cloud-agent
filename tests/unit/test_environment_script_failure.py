"""What a run records of its environment: the receipt, or the script's own failure and no other."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.process_backend import ProcessBackend
from tests.support.sandbox_manager_stand_ins import (
    ArchiveController,
    SharedSupervisor,
    deliver_archive_policy,
)
from tests.unit.test_agent_runner import _run_shared_boundary_case

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment import environment_preparation
from cloud_agent_host.environment.environment_preparation import (
    SCRIPT_ERROR_OUTPUT_CHARS,
    EnvironmentPreparation,
    EnvironmentScriptFailed,
    script_error_output,
)
from cloud_agent_host.manager_api.context import TERMINAL_UNAVAILABLE
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_host.session_lifecycle import OWNER_READABLE_HEADER
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.secret_redaction import SecretRedactor

_SECRET = "demo-secret-123456"
_DOCKER = "Error response from daemon: container 4f1c on node-7.internal is not running"


class _Script:
    """A script that ended, with a receipt unless only its exec did."""

    def __init__(self, output: bytes, code: int, *, receipt: bool = True, stderr: str = "") -> None:
        self.output = output
        self.code = code
        self.receipt = receipt
        self.stderr = stderr
        self.script_bytes: int | None = None

    def byte_chunks(self):
        yield self.output

    def poll(self) -> int | None:
        if not self.receipt:
            return None
        self.script_bytes = len(self.output)
        return self.code

    def wait(self) -> int:
        return self.code

    def kill(self) -> None:
        pass

    def stderr_text(self) -> str:
        return self.stderr


def _backend(script: Any) -> Any:
    inspection = SimpleNamespace(container_id="exact", running=True, started_at="boot-one")
    return SimpleNamespace(
        spec=SimpleNamespace(container_name="container"),
        manager=SimpleNamespace(
            inspect=lambda _name: inspection,
            exec_capture=lambda *_args, **_kwargs: SimpleNamespace(returncode=0),
            markers=SimpleNamespace(
                read_environment_setup_marker=lambda *_args, **_kwargs: None,
            ),
            backend=SimpleNamespace(gid=10001),
        ),
        spawn_environment_script=lambda **_kwargs: script,
    )


def _failure(tmp_path, script: Any, **environment: Any) -> SandboxError:
    bound = BoundEnvironment(
        binding_id="bound",
        variables=[{"name": "TOKEN", "value": _SECRET, "secret": True, "phase": "both"}],
        **(environment or {"setup_script": "./install"}),
    )
    with pytest.raises(SandboxError) as raised:
        EnvironmentPreparation(tmp_path).prepare(_backend(script), bound)
    return raised.value


def test_a_failed_script_says_its_phase_exit_code_and_masked_output(tmp_path):
    error = _failure(
        tmp_path, _Script(b"npm ci\nauth " + _SECRET.encode() + b"\nnpm ERR! 401\n", 3)
    )

    assert isinstance(error, EnvironmentScriptFailed)
    assert str(error) == ("Environment setup failed (3): npm ci\nauth [secret:TOKEN]\nnpm ERR! 401")


def test_a_failed_start_script_that_wrote_nothing_says_so(tmp_path):
    error = _failure(tmp_path, _Script(b"", 1), start_script="./serve")

    assert str(error) == "Environment start failed (1): It wrote no output."


def test_what_docker_said_is_never_part_of_a_scripts_failure(tmp_path):
    # The script failed by itself, and its exec wrote an error of its own too.
    script_failed = _failure(tmp_path / "script", _Script(b"no space\n", 1, stderr=_DOCKER))
    assert str(script_failed) == "Environment setup failed (1): no space"

    # Only the exec failed: there is no receipt, so no failure of the script.
    exec_failed = _failure(
        tmp_path / "exec", _Script(b"half\n", 137, receipt=False, stderr=_DOCKER)
    )
    assert not isinstance(exec_failed, EnvironmentScriptFailed)


def test_a_step_whose_exec_failed_shows_nothing_docker_said(tmp_path, caplog):
    steps: list[dict[str, Any]] = []
    script = _Script(b"half\n", 137, receipt=False, stderr=_DOCKER)
    with pytest.raises(SandboxError) as raised:
        EnvironmentPreparation(tmp_path).prepare(
            _backend(script),
            BoundEnvironment(binding_id="bound", setup_script="./install"),
            callback=steps.append,
        )

    said = "The script could not be run to its end."
    assert (steps[-1]["output"], steps[-1]["detail"]) == ("half\n", said)
    assert str(raised.value) == f"Environment setup failed (137): {said}"
    # The log quotes the cause as Python would.
    assert repr(_DOCKER)[1:-1] in caplog.text


def test_a_script_out_of_time_says_so_over_its_output(tmp_path, monkeypatch):
    class _Endless(_Script):
        def byte_chunks(self):
            yield self.output
            ended.wait(10)

        def poll(self) -> None:
            return None

        def kill(self) -> None:
            ended.set()

    ended = threading.Event()
    run_setup = environment_preparation.run_setup
    monkeypatch.setattr(
        environment_preparation,
        "run_setup",
        lambda **kwargs: run_setup(**{**kwargs, "timeout_s": 0.5}),
    )

    error = _failure(tmp_path, _Endless(b"downloading\n", 0, stderr=_DOCKER))

    assert str(error) == (
        "Environment setup failed (124): It ran longer than 900 seconds.\ndownloading"
    )


def test_a_stopped_script_is_no_failure_of_its_own(tmp_path):
    cancel = threading.Event()
    cancel.set()
    bound = BoundEnvironment(binding_id="bound", setup_script="./install")

    with pytest.raises(SandboxError) as raised:
        EnvironmentPreparation(tmp_path).prepare(
            _backend(_Script(b"half\n", 1)), bound, cancel=cancel
        )

    assert not isinstance(raised.value, EnvironmentScriptFailed)


def test_the_quoted_output_is_plain_text():
    redactor = SecretRedactor({"TOKEN": _SECRET})
    written = (
        "\x1b]0;title\x07\x1b[1;31mERR\x1b[0m\r\n"
        "10%\r55%\r100%\n"
        # Hidden from the masking of the stream by the color in its middle.
        "key demo-sec\x1b[32mret-123456\x00\n"
    )

    assert script_error_output(written, redactor) == "ERR\n100%\nkey [secret:TOKEN]"
    # A title that never ends hides no line after its own.
    assert script_error_output("a\n\x1b]0;x\nnpm ERR!\n", redactor) == "a\n\nnpm ERR!"


def test_the_quoted_output_is_the_bounded_end_from_a_whole_line():
    redactor = SecretRedactor({})

    lines = script_error_output("".join(f"line {n}\n" for n in range(1000)), redactor)
    assert len(lines) <= SCRIPT_ERROR_OUTPUT_CHARS
    assert lines.endswith("line 998\nline 999")
    assert all(line.startswith("line ") for line in lines.split("\n"))

    one_line = script_error_output("x" * 5000, redactor)
    assert one_line == "x" * SCRIPT_ERROR_OUTPUT_CHARS

    # A long line that the cut splits is the error, not a rest to drop.
    long_line = script_error_output("y" * 3000 + " the cause\nexit status 1\n", redactor)
    assert long_line.endswith("yy the cause\nexit status 1")
    assert len(long_line) == SCRIPT_ERROR_OUTPUT_CHARS


def _script_failure(output: str = "npm ERR! 401") -> EnvironmentScriptFailed:
    result = SimpleNamespace(exit_code=3, timed_out=False)
    return EnvironmentScriptFailed("setup", result, timeout_s=900, output=output)  # type: ignore[arg-type]


async def _refused(
    monkeypatch: pytest.MonkeyPatch, path: str, body: dict, error: Exception
) -> httpx.Response:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    archive = ArchiveController([])
    supervisor = SharedSupervisor(archive_policy=ControllerArchivePolicy(archive))  # type: ignore[arg-type]
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="secret",
        shared_session_supervisor=supervisor,  # type: ignore[arg-type]
        sandbox_archive_controller=archive,  # type: ignore[arg-type]
    )
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://manager"
    ) as client:
        await deliver_archive_policy(client, "secret")
        monkeypatch.setattr(supervisor, "prepare_environment", fail, raising=False)
        return await client.post(
            f"/workspaces/athr_source/{path}",
            headers={"X-Agent-Workspace-Token": "secret"},
            json=body,
        )


_BOUND = {"environment": {"binding_id": "bound", "setup_script": "./install"}}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["environment/prepare", "terminals"])
async def test_the_sandbox_manager_answers_with_the_whole_script_failure(monkeypatch, path):
    error = _script_failure("x" * SCRIPT_ERROR_OUTPUT_CHARS)

    response = await _refused(monkeypatch, path, _BOUND, error)

    assert response.status_code == 422
    assert response.json() == {"detail": str(error)}
    assert response.headers[OWNER_READABLE_HEADER] == "1"


@pytest.mark.asyncio
async def test_any_other_sandbox_error_of_a_preparation_stays_generic(monkeypatch):
    response = await _refused(monkeypatch, "environment/prepare", _BOUND, SandboxError(_DOCKER))

    assert response.status_code == 500
    assert response.json() == {
        "detail": "sandbox manager failed unexpectedly "
        "(SandboxError in POST /workspaces/{workspace_id}/environment/prepare)"
    }


@pytest.mark.asyncio
async def test_a_terminal_hides_dockers_text_from_its_owner_and_logs_it_masked(monkeypatch, caplog):
    variable = {"name": "TOKEN", "value": _SECRET, "phase": "setup"}
    bound = {"environment": {**_BOUND["environment"], "variables": [variable]}}

    response = await _refused(
        monkeypatch, "terminals", bound, SandboxError(f"{_DOCKER}\n{_SECRET}")
    )

    assert response.status_code == 503
    assert response.json() == {"detail": TERMINAL_UNAVAILABLE}
    logged = [
        record.getMessage()
        for record in caplog.records
        if getattr(record, "event", None) == "terminal_request_failed"
    ]
    assert logged == [f"terminal request failed: SandboxError: '{_DOCKER}\\n[secret:TOKEN]'"]


def test_the_runner_records_the_script_failure_as_the_runs_reason(monkeypatch):
    # The largest one, through the runner's own reading of the sandbox manager's answer.
    said = str(_script_failure("npm ERR!\n" + "x" * (SCRIPT_ERROR_OUTPUT_CHARS - 9)))
    manager = SandboxManagerClient("http://manager", "secret")
    manager._client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (
                httpx.Response(200, json={})
                if request.url.path == "/health"
                else httpx.Response(
                    422, json={"detail": said}, headers={OWNER_READABLE_HEADER: "1"}
                )
            )
        )
    )
    environment = BoundEnvironment(binding_id="bound", setup_script="./install")
    with pytest.raises(SandboxManagerError) as refused:
        manager.prepare_environment("athr_source", environment, activation_owner="attempt:1")
    manager.close()

    def configure(_control, supervisor, _finish):
        supervisor.prepare_environment.side_effect = refused.value

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=configure,
        job_changes={"environment": environment},
    )

    assert result == 2
    assert finish.call_args.args[:2] == ("failed", said)
    errors = [
        call.args[0].payload
        for call in control.append_event.call_args_list
        if call.args[0].event_type == "error"
    ]
    assert errors == [{"text": said}]
    control.admit_chat_turn.assert_not_called()


def test_the_receipt_of_a_prepared_environment_goes_beside_the_log(monkeypatch):
    """The control plane acts on what the host says of it, and on no record."""
    receipt = {"binding_id": "b", "status": "ready"}

    def configure(_control, supervisor, _finish):
        supervisor.prepare_environment.side_effect = lambda *_args, **_kwargs: receipt

    result, control, _supervisor, _finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=configure,
        job_changes={"environment": BoundEnvironment(binding_id="b", setup_script="npm ci")},
    )

    assert result == 0
    (told,) = [
        call
        for call in control.append_event.call_args_list
        if call.args[0].payload.get("phase") == "environment_prepared"
    ]
    assert told.args[0].payload == {"phase": "environment_prepared", **receipt}
    assert told.kwargs["news"] == {"environment": receipt}
