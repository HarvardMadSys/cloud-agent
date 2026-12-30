"""What a retained chat's network proof keeps, and the checks a spawn and an install make."""

from __future__ import annotations

import functools
import time
from typing import TYPE_CHECKING, Concatenate, ParamSpec, TypeVar

from cloud_agent_host.container.chat_sandbox_models import ChatSandboxStatus, RetainedChatLost
from cloud_agent_host.container.exact_container import NOT_RUNNING
from cloud_agent_host.container.github_relay_trust import ensure_github_relay_trust
from cloud_agent_host.container.install_locks import install_lock
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.container.chat_sandbox_models import (
        ChatSandboxInspection,
        ChatSandboxSpec,
    )
    from cloud_agent_host.container.sandbox_commands import SandboxCommands

Proved = TypeVar("Proved")
ProofArgs = ParamSpec("ProofArgs")


def network_proof(
    method: Callable[Concatenate[ChatSandboxManager, ChatSandboxSpec, ProofArgs], Proved],
) -> Callable[Concatenate[ChatSandboxManager, ChatSandboxSpec, ProofArgs], Proved]:
    """Make a method that proves ``spec``'s network keep that proof, or withdraw it on error."""

    @functools.wraps(method)
    def proving(
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        /,
        *args: ProofArgs.args,
        **kwargs: ProofArgs.kwargs,
    ) -> Proved:
        proved_from = time.monotonic()
        try:
            result = method(manager, spec, *args, **kwargs)
        except BaseException:
            manager.exact.proven.withdraw_proof(spec)
            raise
        manager.exact.proven.note_proof(spec, proved_from)
        return result

    return proving


def standing_network_proof(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    current: ChatSandboxInspection,
    *,
    max_age_s: float,
) -> float | None:
    """When the network proof ``current`` may still be admitted on began; ``None`` if none.

    It stands for under ``max_age_s``, only for exactly the container it proved, not restarted
    since, on exactly the bridge object it was proved on, with no failed proof or unproven start
    since. The host's rules are still required: the guard checks again, or raises, once its own
    verification lapses.
    """
    standing = manager.exact.proven.standing_proof(spec)
    if standing is None:
        return None
    proved, proved_from = standing
    seen = (current.container_id, current.started_at, current.networks, current.network_ids)
    if (
        manager.exact.guest_unproven(current.container_id)
        or time.monotonic() - proved_from >= max_age_s
        or not current.running
        or current.status is not ChatSandboxStatus.RUNNING
        or not current.started_at
        or seen != (proved.container_id, proved.started_at, proved.networks, proved.network_ids)
        or current.networks != (manager.network.network_for(spec),)
    ):
        return None
    manager.network.require_host_rules()
    return proved_from


def install_once(
    commands: SandboxCommands, spec: ChatSandboxSpec, key: str, install: Callable[[], object]
) -> None:
    """Run ``install`` under the container's install lock, unless it already did for ``key``.

    ``key`` names a root-owned file no member can change, which ``install`` finds or puts in place,
    raising otherwise. The check comes before the lock, so a launch whose file is in place does not
    queue behind another install into the container.
    """
    proven = commands.exact.proven.get(spec)
    if commands.exact.proven.holds_helper(proven, key):
        return
    with install_lock(spec.container_name):
        # Another launch, or the guest's warm-up, may have installed it while this one waited.
        if not commands.exact.proven.holds_helper(proven, key):
            install()
            commands.exact.proven.note_helper(proven, key)


def spawn_target(
    commands: SandboxCommands,
    spec: ChatSandboxSpec,
    env: dict[str, str] | None = None,
    *,
    not_running: str = NOT_RUNNING,
    offline: bool = False,
) -> tuple[ChatSandboxInspection, dict[str, str]]:
    """Inspect the container a process is spawned into, refusing a same-name replacement.

    Also the environment it starts with: ``env`` over the GitHub relay's trust, which every process
    in the sandbox gets but an ``offline`` one, whose caller allows it no connection.
    """
    current = commands.exact.require(spec)
    proven = commands.exact.proven.get(spec)
    if proven is not None and proven.container_id != current.container_id:
        raise RetainedChatLost("chat sandbox container identity changed")
    if not current.running:
        raise SandboxError(not_running)
    trust = {} if offline else ensure_github_relay_trust(commands, spec)
    return current, {**trust, **(env or {})}
