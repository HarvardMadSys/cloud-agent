"""Start a freshly booted Kata guest's observer before its first prompt asks for it.

The first prompt after a boot would otherwise wait 0.8-3 s for the helper to start inside its own
fence. This is that same start, only earlier. A failure is only logged: the prompt's fence then
starts the helper itself.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from cloud_agent_host.container.sandbox import KATA_RUNTIME
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.chat_sandbox_observation import GuestObserverMixin

logger = logging.getLogger("cloud_agent_host.guest_observer_warmup")


def warm_guest_observer(
    manager: GuestObserverMixin, spec: ChatSandboxSpec, container_id: str
) -> threading.Thread | None:
    """Start the observer of the just-proven guest ``container_id`` on a daemon thread.

    Returns the thread, or ``None`` when the sandbox is not a Kata guest or the host has no thread
    to spare.
    """
    if manager.backend.runtime != KATA_RUNTIME:
        return None
    thread = threading.Thread(
        target=_run,
        args=(manager, spec, container_id),
        name="guest-observer-warmup",
        daemon=True,
    )
    try:
        thread.start()
    except RuntimeError as exc:
        _left_to_the_prompt(spec, exc)
        return None
    return thread


def _run(manager: GuestObserverMixin, spec: ChatSandboxSpec, container_id: str) -> None:
    with bind(sandbox_id=spec.sandbox_id):
        _warm(manager, spec, container_id)


def _warm(manager: GuestObserverMixin, spec: ChatSandboxSpec, container_id: str) -> None:
    try:
        with manager._guest_observers.container(spec.container_name) as observers:
            proven = manager.exact.proven.get(spec)
            if observers.active or proven is None or proven.container_id != container_id:
                # A restart would invalidate the open cursor, or the name now holds another
                # container.
                return
            manager._guest_observer_controller(spec).ensure()
    except Exception as exc:
        _left_to_the_prompt(spec, exc)


def _left_to_the_prompt(spec: ChatSandboxSpec, exc: Exception) -> None:
    logger.info(
        "Kata guest observer did not start ahead of the first prompt; that prompt starts it",
        extra={
            "event": "guest_observer_warmup_failed",
            "sandbox_id": spec.sandbox_id,
            "detail": str(exc)[:300],
        },
    )
