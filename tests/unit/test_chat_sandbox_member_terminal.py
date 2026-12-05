"""A terminal that runs one command as a chat's member: the agent's own sign-in.

A chat on its owner's own subscription signs in with the agent's own login
command, run as that chat's member UID so the login lands in the member's own
home and tmpfs (``cloud_agent_host.subscription_sign_in``).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cloud_agent_host.container.chat_sandbox import (
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
    ChatSandboxManager,
)
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from tests.unit.test_chat_sandbox import _inspect_payload, _spec


def test_a_member_terminal_runs_its_one_command_as_that_member(monkeypatch):
    spec = _spec()
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    payload = _inspect_payload(spec, status="running", running=True)
    popen_calls: list[list[str]] = []

    class Process:
        stdout = None

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=payload, stderr=""),
    )
    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox.subprocess.Popen",
        lambda argv, **_kwargs: popen_calls.append(list(argv)) or Process(),
    )

    terminal = manager.spawn_terminal(
        spec, rows=24, cols=80, argv=["codex", "login", "--device-auth"], member_slot=2
    )
    assert terminal.wait() == 0

    (command,) = popen_calls
    assert command[command.index("--user") + 1] == f"{MEMBER_UID_BASE + 2}:{manager.backend.gid}"
    script, _name, pidfile, _rcfile, _bashrc, *argv = command[command.index("-c") + 1 :]
    assert argv == ["codex", "login", "--device-auth"]
    assert 'exec "$@"' in script
    # Its pidfile is in the member's own tmpfs, which only that UID can write.
    assert pidfile.startswith(f"{MEMBER_TMPFS_ROOT}/2/terminal-")
    for refused in (
        {"argv": None, "member_slot": 2},
        {"argv": ["sh"], "member_slot": 2, "user_uid": 31000},
        {"argv": ["sh"], "member_slot": spec.resident_slot_capacity},
    ):
        with pytest.raises(SandboxError):
            manager.spawn_terminal(spec, rows=24, cols=80, **refused)
