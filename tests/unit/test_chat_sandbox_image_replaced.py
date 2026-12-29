"""Creating a group's container after its pinned local image was replaced (#219).

An attempt can reserve a group and stop before Docker returns a container. A
later attempt creates the container from the image the group was reserved
with. Once a deploy replaces that locally built image, Docker cannot find or
fetch it, and the owner is told so in words they can act on, not with Docker's
"No such image". A container that already holds the group's name is adopted
first, so only a creation that really needs the image can be refused.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import (
    IMAGE_REPLACED_BEFORE_CREATE,
    SandboxImageReplaced,
)
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.network.chat_sandbox_network import ChatSandboxNetwork

_LOCAL = "sha256:" + "8" * 64
#: How Docker's containerd image store names a locally built image.
_LOCAL_NAMED = "cloud-agent-job@" + _LOCAL
_PULLABLE = "registry.example.com/agent/sandbox@sha256:" + "8" * 64


@pytest.fixture(autouse=True)
def _plain_group_network(monkeypatch):
    """Creation only, on one fixed bridge; the group network is tested elsewhere."""
    monkeypatch.setattr(ChatSandboxNetwork, "network_for", lambda _self, _spec: "agent-net")
    monkeypatch.setattr(ChatSandboxNetwork, "require_host_rules", lambda _self: None)


def _spec(image: str) -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="athr_01",
        sandbox_id="asbx_01",
        generation=1,
        runtime_id="claude-code",
        runtime_version="2.1.220",
        sandbox_image_digest=image,
    )


def _create_fails(monkeypatch, stderr: str) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(argv, **_kwargs):
        calls.append(list(argv))
        if argv[1:3] == ["container", "inspect"]:
            return SimpleNamespace(
                returncode=1, stdout="", stderr=f"Error: No such container: {argv[-1]}"
            )
        if argv[1] == "create":
            return SimpleNamespace(returncode=125, stdout="", stderr=stderr)
        raise AssertionError(argv)

    monkeypatch.setattr("cloud_agent_host.container.chat_sandbox.subprocess.run", fake_run)
    return calls


def _missing(image: str, *, pull: bool) -> str:
    """What Docker 29 prints when ``docker create`` does not find ``image``."""
    if not pull:
        return f"Error response from daemon: No such image: {image}"
    return (
        f"Unable to find image '{image}' locally\n"
        f"Error response from daemon: pull access denied for {image.partition('@')[0]}, "
        "repository does not exist or may require 'docker login'"
    )


@pytest.mark.parametrize("image", [_LOCAL, _LOCAL_NAMED], ids=["id", "name"])
def test_a_create_from_a_replaced_local_image_is_refused_in_words_the_owner_can_act_on(
    monkeypatch, image
):
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    command = manager.build_create_command(_spec(image))
    pull = command[command.index("--pull") + 1] != "never" if "--pull" in command else True
    # Docker never looks elsewhere for a bare id.
    _create_fails(monkeypatch, _missing(image, pull=pull and image != _LOCAL))

    with pytest.raises(SandboxImageReplaced) as refused:
        manager.create(_spec(image))

    assert str(refused.value) == IMAGE_REPLACED_BEFORE_CREATE
    assert "No such image" not in str(refused.value)
    # Still a SandboxError, so every caller that handles a failed creation does.
    assert isinstance(refused.value, SandboxError)


def test_docker_may_fetch_only_a_pullable_image():
    manager = ChatSandboxManager(ContainerBackend(image="img"))

    assert "--pull" in manager.build_create_command(_spec(_LOCAL_NAMED))
    assert "--pull" not in manager.build_create_command(_spec(_PULLABLE))


@pytest.mark.parametrize(
    ("image", "override", "stderr"),
    [
        # Docker fetches a pullable digest itself; its failure is another one.
        (_PULLABLE, None, f"Error response from daemon: No such image: {_PULLABLE}"),
        # A checkpoint's or snapshot's image is not the group's pinned one.
        (_LOCAL, _LOCAL, f"Error response from daemon: No such image: {_LOCAL}"),
        # Any other failure reads as it always has.
        (_LOCAL, None, "Error response from daemon: conflict"),
    ],
    ids=["pullable", "override", "other-failure"],
)
def test_other_failed_creations_keep_dockers_own_reason(monkeypatch, image, override, stderr):
    _create_fails(monkeypatch, stderr)
    manager = ChatSandboxManager(ContainerBackend(image="img"))

    with pytest.raises(SandboxError, match="chat sandbox could not be created") as failed:
        manager.create(_spec(image), image=override)

    assert not isinstance(failed.value, SandboxImageReplaced)
