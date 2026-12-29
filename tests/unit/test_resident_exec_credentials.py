"""A runtime's credentials reach its resident exec by name, never on the client's argv."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest
from tests.support.model_urls import connection_url
from tests.unit.test_chat_sandbox import _inspect_payload

from cloud_agent_host.cli_connection import RuntimeMCPConfig
from cloud_agent_host.container.chat_sandbox import (
    CHAT_STATE_DIR,
    CHAT_WORKDIR,
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
)
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.runtimes import get_runtime, registered_runtimes
from cloud_agent_shared.model_connections import runtime_protocol


@pytest.mark.parametrize("name", [n for n in registered_runtimes() if runtime_protocol(n)])
def test_every_runtime_credential_reaches_a_resident_exec_by_name_only(monkeypatch, name):
    """Each runtime's live grant and MCP token stay off the resident client's argv."""
    grant, token = "agr.grant-sentinel", "mcp-token-sentinel"
    runtime = get_runtime(name)
    arguments = {
        "workdir": CHAT_WORKDIR,
        "model": "glm-5.1",
        "model_base_url": connection_url(name),
        "credential": grant,
        "mcp_config": RuntimeMCPConfig(
            server_ids=("server",), base_url="http://agent-mcp:8000", credential=token
        ),
        "session_state_dir": CHAT_STATE_DIR,
        "activation_dir": f"{ACTIVATION_TMPFS}/{name}",
    }
    accepted = inspect.signature(runtime.prepare_live).parameters
    _argv, env = runtime.prepare_live(
        **{key: value for key, value in arguments.items() if key in accepted}
    )
    carrying = {key for key, value in env.items() if grant in value or token in value}
    assert carrying, f"{name} handed over no credential at all"
    spec = ChatSandboxSpec(
        thread_id="athr_shared",
        sandbox_id="asbx_shared",
        generation=1,
        runtime_id=name,
        resident_slot_capacity=2,
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    payload = _inspect_payload(spec, status="running", running=True)
    popen_calls: list[tuple[list[str], dict]] = []

    class Process:
        stdin = None
        stdout = None
        stderr = None

        def poll(self):
            return None

    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=payload, stderr=""),
    )

    def fake_popen(argv, **kwargs):
        popen_calls.append((list(argv), kwargs))
        return Process()

    monkeypatch.setattr("cloud_agent_host.container.chat_sandbox.subprocess.Popen", fake_popen)

    manager.spawn(
        spec,
        ["agent-cli"],
        env=env,
        live_input=True,
        user_uid=MEMBER_UID_BASE,
        user_gid=manager.backend.gid,
        process_pidfile=f"{MEMBER_TMPFS_ROOT}/0/resident-{'a' * 32}.pid",
    )

    command, kwargs = popen_calls[0]
    assert not any(grant in part or token in part for part in command)
    for key in carrying:
        assert command[command.index(key) - 1] == "--env"
        assert kwargs["env"][key] == env[key]
