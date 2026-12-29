"""The commands part of a sandbox: what every other part and installer runs its commands through.

A container outlives the release that made it, so the whole command is pinned here.
"""

from __future__ import annotations

import pytest

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend

_SPEC = ChatSandboxSpec(
    thread_id="athr_01", sandbox_id="asbx_01", generation=1, runtime_id="claude-code"
)


def _manager(runtime: str | None = None) -> ChatSandboxManager:
    return ChatSandboxManager(
        ContainerBackend(image="img", runtime=runtime, uid=1000, gid=1001, docker_binary="docker")
    )


def test_the_parts_of_a_sandbox_share_its_one_identity_gate():
    """The gate remembers the guests whose network is unproven; a second one would let them run."""
    manager = _manager()

    assert manager.commands.exact is manager.exact
    assert manager.commands.headroom._exact is manager.exact
    assert manager.files.exact is manager.exact
    assert manager.markers.exact is manager.exact
    assert manager.terminals.commands is manager.commands


@pytest.mark.parametrize(
    ("runtime", "live", "wrapper"),
    [
        (None, False, []),
        (None, True, []),
        (
            KATA_RUNTIME,
            False,
            [
                *("/usr/bin/setpriv", "--no-new-privs", "--"),
                *("/bin/sh", "-c", 'exec "$@" </dev/null', "sh"),
            ],
        ),
        (KATA_RUNTIME, True, ["/usr/bin/setpriv", "--no-new-privs", "--"]),
    ],
)
def test_a_command_enters_its_container_the_same_way_in_every_release(runtime, live, wrapper):
    command = _manager(runtime).commands.build_exec_command(
        _SPEC,
        ["git", "status"],
        env={"TOKEN": "secret-value", "HTTPS_PROXY": "http://proxy:1"},
        workdir="/workspace",
        interactive=live,
        tty=live,
        user_uid=11001,
        container_id="c1",
    )

    assert command == [
        *("docker", "exec"),
        *(("--interactive", "--tty") if live else ()),
        *("--user", "11001:1001", "--workdir", "/workspace"),
        # A credential goes by name, its value through the Docker CLI's own environment.
        *("--env", "HTTPS_PROXY=http://proxy:1", "--env", "TOKEN"),
        "c1",
        *wrapper,
        *("git", "status"),
    ]
