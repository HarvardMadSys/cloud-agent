"""The sandbox's shared browser service (browser contract v1).

The sandbox image ships Chromium and ``cloud-agent-browser``. One browser serves a whole
sandbox group, whose members share its tabs and sign-ins.

It runs as its own user, ``agent-browser``: the reap at a turn's end kills every process of
the member's UID, and the browser outlives any one member. The host starts the service before
each member launch; Chromium itself starts when a tool first connects. A sandbox whose browser
did not start keeps working.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import BROWSER_SERVICE_UID
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands

logger = logging.getLogger(__name__)

LAUNCHER = "/usr/local/bin/cloud-agent-browser"
#: The service answers once it serves; it does not wait for Chromium.
SERVICE_START_TIMEOUT_S = 30


def ensure_browser_service(commands: SandboxCommands, spec: ChatSandboxSpec) -> None:
    """Start the group's browser service unless it runs; log, not raise, a failure."""
    try:
        result = commands.exec_capture(
            spec,
            [LAUNCHER, "service", "start"],
            workdir="/",
            timeout_s=SERVICE_START_TIMEOUT_S,
            user_uid=BROWSER_SERVICE_UID,
            user_gid=commands.backend.gid,
        )
    except SandboxError as exc:
        logger.warning("sandbox browser service for %s did not start: %s", spec.container_name, exc)
        return
    if result.returncode == 0:
        return
    logger.warning(
        "sandbox browser service for %s did not start (status %s): %s",
        spec.container_name,
        result.returncode,
        result.stderr.decode("utf-8", "replace")[-300:].strip(),
    )
