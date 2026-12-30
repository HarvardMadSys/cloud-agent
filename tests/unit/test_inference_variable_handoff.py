"""Owner inference credentials reach the agent's commands, never the agent CLI."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from functools import partial
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tests.support.member_loopback import HELPER_IN_PLACE
from tests.support.owners import launch_connection

from cloud_agent.sandbox_manager.sandbox_commands import prepare_environment
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient as ControlPlaneClient,
)
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_members import (
    MEMBER_REAPER_TARGET,
    member_inference_env_path,
)
from cloud_agent_host.container.chat_sandbox_models import MEMBER_TMPFS_ROOT, MEMBER_UID_BASE
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.sandbox_browser import LAUNCHER
from cloud_agent_host.sandbox_manager_client import (
    SandboxManagerClient,
)
from cloud_agent_host.sandbox_mcp import GATEWAY
from cloud_agent_shared.environment import (
    INFERENCE_NAMES,
    BoundEnvironment,
    EnvironmentVariable,
    inference_handoff,
    validate_name,
)


def _fake(label: str) -> str:
    """A placeholder credential, built so a secret scanner never sees a literal."""
    return f"{label}-{'0123456789' * 2}"


OWNER_OPENAI = _fake("owner-openai")
# What a CLI launch puts in its own environment: the platform's credential.
PLATFORM = {
    "OPENAI_API_KEY": _fake("platform-grant"),
    "OPENAI_BASE_URL": "http://gateway/v1",
    "ANTHROPIC_API_KEY": _fake("platform-grant"),
    "ANTHROPIC_BASE_URL": "http://gateway",
}


def _bound(*variables: EnvironmentVariable) -> BoundEnvironment:
    return BoundEnvironment(binding_id="binding", variables=list(variables))


def test_an_owner_may_set_an_inference_credential():
    for name in INFERENCE_NAMES:
        assert validate_name(name) == name


@pytest.mark.parametrize("name", ["ANTHROPIC_MODEL", "CODEX_API_KEY"])
def test_names_that_configure_the_agent_cli_stay_reserved(name):
    with pytest.raises(ValueError, match="reserved"):
        validate_name(name)


def _bash_sees(script: str, names: list[str]) -> dict[str, str | None]:
    """What a non-interactive bash started with the platform values reports."""
    if shutil.which("bash") is None:
        pytest.skip("needs bash")
    probe = "; ".join(f'printf "%s\\0" "${{{name}-<unset>}}"' for name in names)
    with subprocess.Popen(
        ["bash", "-c", f"source /dev/stdin <<'HANDOFF'\n{script}HANDOFF\n{probe}"],
        env={"PATH": "/usr/bin:/bin", **PLATFORM},
        stdout=subprocess.PIPE,
    ) as process:
        output, _ = process.communicate(timeout=10)
    values = output.decode().split("\0")[:-1]
    return {
        name: None if value == "<unset>" else value
        for name, value in zip(names, values, strict=True)
    }


def test_a_family_the_owner_set_is_entirely_the_owners():
    rest, script = inference_handoff({"OPENAI_API_KEY": OWNER_OPENAI, "APP_ENV": "development"})
    assert rest == {"APP_ENV": "development"}
    names = ["OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"]
    assert _bash_sees(script, names) == {
        "OPENAI_API_KEY": OWNER_OPENAI,
        # Never left at the gateway's address with the owner's key.
        "OPENAI_BASE_URL": None,
        # A family the owner did not set is the platform's, as before.
        "ANTHROPIC_API_KEY": PLATFORM["ANTHROPIC_API_KEY"],
        "ANTHROPIC_BASE_URL": PLATFORM["ANTHROPIC_BASE_URL"],
    }


def test_values_are_quoted_and_never_executed(tmp_path):
    marker = tmp_path / "executed"
    hostile = f'it\'s "$(touch {marker})" `touch {marker}` $HOME\nsecond line'
    _rest, script = inference_handoff(
        {"ANTHROPIC_AUTH_TOKEN": hostile, "ANTHROPIC_BASE_URL": "https://api.example"}
    )
    seen = _bash_sees(script, ["ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"])
    assert seen == {
        "ANTHROPIC_AUTH_TOKEN": hostile,
        "ANTHROPIC_BASE_URL": "https://api.example",
        "ANTHROPIC_API_KEY": None,
    }
    assert not marker.exists()


def _launch_context(environment: BoundEnvironment | None = None, **changes: Any):
    events: list[tuple] = []

    def spawn(spec, argv, **kwargs):
        events.append(("spawn", kwargs["env"]))
        return object()

    manager = SimpleNamespace(
        backend=SimpleNamespace(gid=10001, base_env=lambda: {}),
        reap_member_processes=lambda spec, **kwargs: None,
        # The sandbox's shared browser service, started before every CLI.
        exec_capture=lambda spec, argv, **kwargs: subprocess.CompletedProcess(argv, 0, b"", b""),
        write_member_inference_env=lambda spec, script, **kwargs: events.append(
            ("write", script, kwargs)
        ),
        spawn=spawn,
        await_member_launch=lambda spec, **kwargs: None,
        exact=HELPER_IN_PLACE,
    )
    manager.commands = manager
    spec = ChatSandboxSpec(
        thread_id="athr_owner",
        sandbox_id="asbx_owner",
        generation=1,
        runtime_id="claude-code",
    )
    launch = ResidentLaunch(
        thread_id="athr_owner",
        runtime_id="claude-code",
        runtime_version=None,
        native_session_id=None,
        model="model",
        reasoning_effort=None,
        credential="grant",
        slot_id=2,
        environment=environment,
        **{**launch_connection("claude-code"), **changes},
    )
    context = ResidentTransportFactory(manager)._launch_context(spec, launch, credential="grant")
    return context, events


def test_the_cli_launch_keeps_owner_inference_credentials_for_its_bash():
    owner_key = _fake("owner-anthropic")
    context, events = _launch_context(
        _bound(
            EnvironmentVariable(name="ANTHROPIC_API_KEY", value=owner_key),
            EnvironmentVariable(name="APP_ENV", value="development", secret=False),
        )
    )
    assert "ANTHROPIC_API_KEY" not in context.base_env
    assert context.base_env["APP_ENV"] == "development"
    assert context.base_env["BASH_ENV"] == member_inference_env_path(2)
    context.spawn_live(["claude"], {**context.base_env, **PLATFORM})
    write, spawn = events
    assert write[0] == "write"
    assert f"export ANTHROPIC_API_KEY={owner_key}" in write[1]
    assert write[2] == {"slot_id": 2, "user_uid": MEMBER_UID_BASE + 2, "user_gid": 10001}
    # The CLI itself still authenticates with the platform's credential.
    assert spawn[1]["ANTHROPIC_API_KEY"] == PLATFORM["ANTHROPIC_API_KEY"]


@pytest.mark.parametrize("environment", [None, "plain"])
def test_a_launch_without_them_writes_nothing(environment):
    bound = _bound(EnvironmentVariable(name="TOKEN", value="private-example"))
    context, events = _launch_context(bound if environment else None)
    context.spawn_live(["claude"], context.base_env)
    assert "BASH_ENV" not in context.base_env
    assert context.base_env.get("TOKEN") == ("private-example" if environment else None)
    assert [event[0] for event in events] == ["spawn"]
    assert inference_handoff({"TOKEN": "private-example"}) == ({"TOKEN": "private-example"}, "")


def test_the_script_crosses_stdin_into_the_member_tmpfs():
    calls = []

    def exec_capture(spec, argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    manager = SimpleNamespace(
        exec_capture=exec_capture,
        _validate_member_identity=ChatSandboxManager._validate_member_identity,
    )
    spec = ChatSandboxSpec(
        thread_id="athr_owner",
        sandbox_id="asbx_owner",
        generation=1,
        runtime_id="codex",
    )
    script = f"unset OPENAI_API_KEY OPENAI_BASE_URL\nexport OPENAI_API_KEY={OWNER_OPENAI}\n"
    path = ChatSandboxManager.write_member_inference_env(
        manager, spec, script, slot_id=1, user_uid=MEMBER_UID_BASE + 1, user_gid=10001
    )
    assert path == member_inference_env_path(1)
    ((argv, kwargs),) = calls
    assert OWNER_OPENAI not in " ".join(argv)
    assert kwargs["input_bytes"] == script.encode()
    assert kwargs["user_uid"] == MEMBER_UID_BASE + 1
    with pytest.raises(ValueError, match="member uid"):
        ChatSandboxManager.write_member_inference_env(
            manager, spec, script, slot_id=1, user_uid=MEMBER_UID_BASE, user_gid=10001
        )


def test_a_launch_without_them_leaves_no_earlier_credentials_in_the_slot(tmp_path):
    """An owner who removes their key also removes it from the member tmpfs."""
    root = tmp_path / "members"
    (root / "1").mkdir(parents=True)
    reaper = tmp_path / "reaper.py"
    reaper.write_text("")

    def exec_capture(spec, argv, *, input_bytes=None, env=None, **kwargs):
        if argv[0] in (LAUNCHER, GATEWAY):  # the browser service, sandbox MCP: not this test's
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        # The member tmpfs, here a directory: run the container command locally.
        # A member's preparation reaches its one exec in a variable, and the reap
        # itself is the reaper's own tests' to exercise.
        local = [part.replace(MEMBER_TMPFS_ROOT, str(root)) for part in argv]
        environment = dict(os.environ)
        for name, value in (env or {}).items():
            local_value = value.replace(MEMBER_TMPFS_ROOT, str(root))
            environment[name] = local_value.replace(MEMBER_REAPER_TARGET, str(reaper))
        return subprocess.run(
            local, input=input_bytes or b"", env=environment, capture_output=True, check=False
        )

    manager = SimpleNamespace(
        exec_capture=exec_capture,
        ensure_member_process_reaper=lambda spec: None,
        _validate_member_identity=ChatSandboxManager._validate_member_identity,
        backend=SimpleNamespace(gid=10001, base_env=lambda: {}, runtime=None),
        spawn=lambda spec, argv, **kwargs: object(),
        await_member_launch=lambda spec, **kwargs: None,
        exact=HELPER_IN_PLACE,
    )
    manager.commands = manager
    manager.reap_member_processes = partial(ChatSandboxManager.reap_member_processes, manager)
    manager.write_member_inference_env = partial(
        ChatSandboxManager.write_member_inference_env, manager
    )
    spec = ChatSandboxSpec(
        thread_id="athr_owner",
        sandbox_id="asbx_owner",
        generation=1,
        runtime_id="codex",
    )
    stored = root / "1" / "inference-env.sh"

    def launch(environment: BoundEnvironment) -> None:
        resident = ResidentLaunch(
            thread_id="athr_owner",
            runtime_id="codex",
            runtime_version=None,
            native_session_id=None,
            model="model",
            reasoning_effort=None,
            credential="grant",
            slot_id=1,
            environment=environment,
            **launch_connection("codex"),
        )
        context = ResidentTransportFactory(manager)._launch_context(
            spec, resident, credential="grant"
        )
        context.spawn_live(["codex", "app-server"], context.base_env)

    launch(_bound(EnvironmentVariable(name="OPENAI_API_KEY", value=OWNER_OPENAI)))
    assert OWNER_OPENAI in stored.read_text()
    # The owner removed the key and refreshed the workspace's runtime variables.
    launch(_bound(EnvironmentVariable(name="TOKEN", value="private-example")))
    assert not stored.exists()


_OWNER_KEY = EnvironmentVariable(name="OPENAI_API_KEY", value=OWNER_OPENAI)


@pytest.mark.asyncio
@pytest.mark.parametrize("client_kind", ["control-plane", "runner"])
async def test_preparation_sends_the_whole_binding(client_kind):
    bound = _bound(_OWNER_KEY).model_copy(
        update={"update_script": "npm run generate", "setup_fingerprint": "f" * 64}
    )
    requests = []

    def respond(request):
        requests.append(request)
        if request.url.path == "/health":
            return httpx.Response(200, json={"ok": True})
        prepared = {"binding_id": "bind", "container_id": "c1", "boot_id": "b1", "steps": []}
        return httpx.Response(200, json=prepared)

    if client_kind == "control-plane":
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            broker = ControlPlaneClient("http://broker", "credential", client=client)
            await prepare_environment(broker, "workspace", bound)
    else:
        supervisor = SandboxManagerClient("http://broker", "credential")
        supervisor._client.close()
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            supervisor._client = client
            supervisor.prepare_environment("workspace", bound)

    assert [request.url.path for request in requests] == [
        "/health",
        "/workspaces/workspace/environment/prepare",
    ]
    environment = json.loads(requests[-1].content)["environment"]
    assert environment["variables"][0]["value"] == OWNER_OPENAI
    assert environment["update_script"] == "npm run generate"
    assert environment["setup_fingerprint"] == "f" * 64
