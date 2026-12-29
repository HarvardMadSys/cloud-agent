"""The running containers behind the host rules, and the rules' renewal on an empty host.

With nothing running there is nothing to verify, but the next start would find the verification
lapsed and spend about a second of its cold start on installing and reading back the rules.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_NAMESPACE_LABEL,
    CHAT_PROBE_LABEL,
    CHAT_SANDBOX_LABEL,
)
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.network.chat_sandbox_network import ChatNetworkContainers

#: The supervisor's logger name, under which operators find these records.
logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

_RUNNING_FORMAT = f'{{{{.ID}}}}\t{{{{.Label "{CHAT_PROBE_LABEL}"}}}}'


def running_deployment_container_ids(
    containers: ChatNetworkContainers,
) -> list[str] | None:
    """List exact running container ids, or ``None`` when Docker cannot answer."""
    try:
        result = containers.exact.run(
            [
                containers.backend.docker_binary,
                "container",
                "ls",
                "--no-trunc",
                "--format",
                _RUNNING_FORMAT,
                "--filter",
                f"label={CHAT_SANDBOX_LABEL}=true",
                "--filter",
                f"label={CHAT_NAMESPACE_LABEL}={containers.backend.sandbox_namespace}",
            ],
            timeout=30,
        )
    except SandboxError:
        return None
    if result.returncode != 0:
        return None
    found: list[str] = []
    for line in result.stdout.splitlines():
        container_id, separator, probe = line.partition("\t")
        if not separator or not container_id:
            return None
        if not probe:
            found.append(container_id)
    return found


class IdleHostRules:
    """Renew the host rules' verification while nothing runs behind them.

    A failure is logged once until a renewal succeeds again. It stops nothing: the next activation
    repeats the same check and refuses on its own.
    """

    def __init__(self, manager: ChatSandboxManager) -> None:
        self._manager = manager
        self._failing = False

    def renew(self) -> bool:
        """Renew the verification if it is getting old; ``False`` when it could not be."""
        try:
            self._manager.network.renew_host_rules()
        except SandboxError as exc:
            if not self._failing:
                logger.warning(
                    "shared_chat_idle_host_rules_unavailable",
                    extra={
                        "event": "shared_chat_idle_host_rules_unavailable",
                        "detail": str(exc)[:300],
                    },
                )
            self._failing = True
        else:
            self._failing = False
        return not self._failing
