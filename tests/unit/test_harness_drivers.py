"""The live Driver → Session → Turn contract."""

from __future__ import annotations

import json

import pytest
from tests.support.model_urls import connection_url

from cloud_agent_host.cli_connection import SubscriptionBaseUrl
from cloud_agent_host.drivers import DriverError, LaunchContext, TurnResult
from cloud_agent_host.observe.tool_windows import TOOL_MARK_HELPER, hook_settings
from cloud_agent_host.runtimes import registered_runtimes
from cloud_agent_host.runtimes.live import get_driver, member_launch
from cloud_agent_shared.model_connections import runtime_protocol
from cloud_agent_shared.subscriptions import subscription_vendor


def test_the_result_contract_is_unrepresentable_to_break():
    with pytest.raises(ValueError, match="non-empty final_output"):
        TurnResult(status="completed", final_output="  ", exit_code=0)


def test_every_registered_runtime_has_a_live_driver():
    for runtime_id in registered_runtimes():
        assert get_driver(runtime_id).runtime.name == runtime_id


def test_only_registered_live_drivers_resolve():
    with pytest.raises(KeyError):
        get_driver("no-such-harness")


@pytest.mark.parametrize("runtime_id", registered_runtimes())
def test_a_cli_is_said_to_mark_its_calls_exactly_when_its_launch_installs_the_hooks(runtime_id):
    """Outside Kata, that fact alone decides whether a turn reads the marks its hooks wrote."""
    vendor = None if runtime_protocol(runtime_id) else subscription_vendor(runtime_id)
    url = SubscriptionBaseUrl(vendor.origin) if vendor else connection_url(runtime_id)
    updates: list[dict] = []
    spawned: list[list[str]] = []

    def spawn_live(argv, _env):
        spawned.append(argv)
        raise DriverError("not started")

    session = get_driver(runtime_id).launch_live(
        LaunchContext(
            workdir="/workspace",
            model_base_url=url,
            credential="" if vendor else "resident-grant",
            state_dir="/agent-state",
            activation_dir="/run/activation",
            spawn_live=spawn_live,
            install_tool_hooks=updates.append,
            member_config_dir="/home/agent-member-2/.claude",
            member_login_dir="/home/agent-member-2/login",
        )
    )
    with pytest.raises(DriverError, match="not started"):
        session.ensure_started(model="m", reasoning_effort=None)
    session.close()

    installed = TOOL_MARK_HELPER in json.dumps([updates, spawned])
    assert member_launch(runtime_id).marks_tool_calls == installed


def test_claude_live_transport_installs_passive_hooks_in_retained_state():
    updates: list[dict] = []
    spawned: list[tuple[list[str], dict[str, str]]] = []

    def spawn_live(argv, env):
        spawned.append((argv, env))
        raise DriverError("not started")

    context = LaunchContext(
        workdir="/workspace",
        model_base_url=connection_url("claude-code"),
        credential="resident-grant",
        state_dir="/agent-state",
        spawn_live=spawn_live,
        install_tool_hooks=updates.append,
        member_config_dir="/home/agent-member-2/.claude",
    )

    session = get_driver("claude-code").launch_live(context)

    assert updates == [hook_settings()]
    with pytest.raises(DriverError, match="not started"):
        session.ensure_started(model="m", reasoning_effort=None)
    ((argv, env),) = spawned
    assert env["CLAUDE_CONFIG_DIR"] == "/home/agent-member-2/.claude"
    assert argv[argv.index("--setting-sources") + 1] == "user"
    session.close()
