"""Atomic absence proof and recreation fence for stale sandbox deletion."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Mapping

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager


def prove_admin_deletion_target_absent(
    *,
    manager: ChatSandboxManager,
    condition: threading.Condition,
    members: Mapping[str, object],
    groups: Mapping[str, object],
    creating: set[str],
    thread_id: str,
    sandbox_id: str,
    container_id: str | None,
    on_absent: Callable[[str], None] | None,
) -> bool:
    """Prove both Docker identities absent; ``on_absent`` then runs with recreation fenced off.

    ``container_id`` is ``None`` for a sandbox that never recorded a container. The proof then rests
    on the name alone, which every container of the sandbox has.
    """
    if container_id == "":
        raise ValueError("an empty container id proves nothing")

    def registered() -> bool:
        return thread_id in members or sandbox_id in groups or sandbox_id in creating

    container_name = ChatSandboxSpec.container_name_for(thread_id, sandbox_id)
    with condition:
        if registered():
            return False
        if on_absent is not None:
            creating.add(sandbox_id)
    try:
        identities = [container_name] if container_id is None else [container_name, container_id]
        if any(manager.inspect(ref) is not None for ref in identities):
            return False
        if on_absent is not None:
            on_absent(container_name)
            return True
        with condition:
            return not registered()
    finally:
        if on_absent is not None:
            with condition:
                creating.discard(sandbox_id)
                condition.notify_all()
