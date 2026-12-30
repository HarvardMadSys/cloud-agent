"""Do a freshly booted Kata guest's once-per-container launch work beside its preparation.

The first agent launch after a boot would otherwise wait for the trusted files a launch needs,
one after another, and for its CLI's binary to be read through virtiofs. This does the same work
while the workspace is checked out. Each install is the launch's own, under the container's install
lock, so a launch that comes early waits for it and never repeats it. A failure is only logged: the
launch then does the work itself, and reports its own error.

A runtime version downloaded after the image was built is left to the launch: Docker holds the
container's lock while it copies those hundreds of MB, which would stall the checkout's own calls.

Everything here runs as root and writes nothing to the workspace, so the archive's census of
workspace writers neither stops it nor counts it.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from cloud_agent_host.container.github_relay_trust import ensure_github_relay_trust
from cloud_agent_host.container.sandbox import KATA_RUNTIME, runtime_bin_dir
from cloud_agent_host.member_setup.compat_helper import install_compat_helper
from cloud_agent_host.runtimes import get_runtime
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec

logger = logging.getLogger("cloud_agent_host.first_launch_warmup")

#: Reading the binary is worth at most this much of the guest's time.
READ_TIMEOUT_S = 30
#: At the lowest priority: the checkout runs beside it.
_READ = 'exec nice -n 19 cat -- "$(command -v -- "$1")" > /dev/null'


def warm_first_launch(
    manager: ChatSandboxManager, spec: ChatSandboxSpec, container_id: str
) -> threading.Thread | None:
    """Prepare the just-proven guest ``container_id`` for its first launch on a daemon thread.

    Returns the thread, or ``None`` when the sandbox is not a Kata guest or the host has no thread
    to spare.
    """
    if manager.backend.runtime != KATA_RUNTIME:
        return None
    thread = threading.Thread(
        target=_run,
        args=(manager, spec, container_id),
        name="first-launch-warmup",
        daemon=True,
    )
    try:
        thread.start()
    except RuntimeError as exc:
        _left_to_the_launch(spec, "thread", exc)
        return None
    return thread


def _run(manager: ChatSandboxManager, spec: ChatSandboxSpec, container_id: str) -> None:
    with bind(sandbox_id=spec.sandbox_id):
        _warm(manager, spec, container_id)


def _warm(manager: ChatSandboxManager, spec: ChatSandboxSpec, container_id: str) -> None:
    steps: tuple[tuple[str, Callable[[], object]], ...] = (
        # First: the checkout's own processes wait for it too, and must not wait behind the rest.
        ("github_relay_trust", lambda: ensure_github_relay_trust(manager.commands, spec)),
        ("member_process_reaper", lambda: manager.ensure_member_process_reaper(spec)),
        ("member_loopback_service", lambda: install_compat_helper(manager.commands, spec)),
        ("runtime_binary", lambda: _read_binary(manager, spec)),
    )
    for name, step in steps:
        proven = manager.exact.proven.get(spec)
        if proven is None or proven.container_id != container_id:
            # Stopped or replaced since: its next boot is prepared by itself.
            return
        try:
            step()
        except Exception as exc:
            _left_to_the_launch(spec, name, exc)


def _read_binary(manager: ChatSandboxManager, spec: ChatSandboxSpec) -> None:
    """Bring the CLI's binary into the guest's page cache; it is hundreds of MB for some."""
    binary = get_runtime(spec.runtime_id).binary
    if spec.runtime_version:
        binary = f"{runtime_bin_dir(spec.runtime_id, spec.runtime_version)}/{binary}"
    manager.exec_capture(
        spec,
        ["/bin/sh", "-c", _READ, "sh", binary],
        workdir="/",
        timeout_s=READ_TIMEOUT_S,
        user_uid=0,
        user_gid=0,
    )


def _left_to_the_launch(spec: ChatSandboxSpec, step: str, exc: Exception) -> None:
    logger.info(
        "a step of the first agent launch was not done ahead of it; that launch does it",
        extra={
            "event": "first_launch_warmup_failed",
            "sandbox_id": spec.sandbox_id,
            "step": step,
            "detail": str(exc)[:300],
        },
    )
