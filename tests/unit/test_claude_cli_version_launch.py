"""A retained chat keeps its Claude Code, and its launch passes only flags that version knows."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest
from tests.support.member_loopback import HELPER_IN_PLACE
from tests.support.model_urls import connection_url
from tests.support.owners import launch_connection

from cloud_agent_host.cli_versions import runtime_probe
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.drivers import DriverError, LaunchContext
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.runtimes.claude.adapter import ClaudeCodeRuntime
from cloud_agent_host.runtimes.live import get_driver

_SNAPSHOT = ["--system-prompt-snapshot", "off"]


def _argv(cli_version: str | None) -> list[str]:
    argv, _env = ClaudeCodeRuntime().prepare_live(
        workdir="/workspace",
        model="glm-5.1",
        model_base_url=connection_url("claude-code"),
        credential="ajt.a.b",
        cli_version=cli_version,
    )
    return argv


def _without_snapshot(argv: list[str]) -> list[str]:
    if "--system-prompt-snapshot" not in argv:
        return argv
    at = argv.index("--system-prompt-snapshot")
    assert argv[at : at + 2] == _SNAPSHOT
    return argv[:at] + argv[at + 2 :]


@pytest.mark.parametrize(
    ("cli_version", "flagged"),
    [
        ("2.1.267", True),
        ("2.2.0", True),
        ("2.1.266", False),
        # No host reported a version: an older CLI would exit on the flag.
        (None, False),
        ("latest", False),
    ],
)
def test_the_snapshot_flag_goes_only_to_a_cli_that_has_it(cli_version, flagged):
    argv = _argv(cli_version)

    assert ("--system-prompt-snapshot" in argv) is flagged
    # Nothing else in the launch depends on the version.
    assert _without_snapshot(argv) == _without_snapshot(_argv("2.1.337"))


def _session_argv(runtime_version: str | None) -> list[str]:
    spawned: list[list[str]] = []

    def spawn_live(argv, _env):
        spawned.append(argv)
        raise DriverError("not started")

    context = LaunchContext(
        workdir="/workspace",
        model_base_url=connection_url("claude-code"),
        credential="resident-grant",
        state_dir="/agent-state",
        spawn_live=spawn_live,
        member_config_dir="/home/agent-member-2/.claude",
        runtime_version=runtime_version,
    )
    session = get_driver("claude-code").launch_live(context)
    with pytest.raises(DriverError, match="not started"):
        session.ensure_started(model="m", reasoning_effort=None)
    return spawned[0]


def test_a_session_launches_the_version_its_context_names():
    assert "--system-prompt-snapshot" in _session_argv("2.1.337")
    assert "--system-prompt-snapshot" not in _session_argv("2.1.220")


def test_the_transport_names_the_version_the_attempt_was_stamped_with():
    manager = SimpleNamespace(
        backend=SimpleNamespace(gid=10001, base_env=lambda: {}),
        reap_member_processes=lambda spec, **kwargs: None,
        exec_capture=lambda spec, argv, **kwargs: subprocess.CompletedProcess(argv, 0, b"", b""),
        spawn=lambda spec, argv, **kwargs: None,
        await_member_launch=lambda spec, **kwargs: None,
        exact=HELPER_IN_PLACE,
    )
    spec = ChatSandboxSpec(
        thread_id="athr_retained",
        sandbox_id="asbx_retained",
        generation=1,
        runtime_id="claude-code",
    )
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]

    for stamped in ("2.1.220", None):
        launch = ResidentLaunch(
            thread_id="athr_retained",
            runtime_id="claude-code",
            runtime_version=stamped,
            native_session_id="native-retained",
            model="model",
            reasoning_effort=None,
            credential="grant",
            slot_id=1,
            **launch_connection("claude-code"),
        )
        context = factory._launch_context(spec, launch, credential="grant")
        assert context.runtime_version == stamped


def test_the_version_check_launches_the_version_it_checks():
    box = SimpleNamespace(docker="docker", id="probe-container")

    context = runtime_probe._context(
        box,  # type: ignore[arg-type]
        "claude-code",
        "2.1.220",
        model_base_url=connection_url("claude-code"),
    )

    assert context.runtime_version == "2.1.220"
