"""Which deployment's control namespace this process commands.

Read from the process's own configuration, never from a request: a browser that could

name its namespace could see, or stop, another deployment's experiment.
"""

from __future__ import annotations

import os
import re
import threading

from cloud_agent.logging_utils import get_logger

logger = get_logger(__name__)

ENV_PROFILING_CONTROL_DEPLOYMENT = "AGENT_OPERATION_PROFILING_DEPLOYMENT"

DEFAULT_DEPLOYMENT = "default"

#: Longest accepted name: it is a database key and appears in logs.
MAX_DEPLOYMENT_CHARS = 64
_DEPLOYMENT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")

#: The refused name already reported: the name is read on every host policy poll.
_REPORTED_REFUSAL: str | None = None
_REPORT_LOCK = threading.Lock()


def profiling_control_deployment() -> str:
    """This process's control namespace.

    A malformed name falls back to the default, and is logged: two deployments sharing

    ``default`` can see and stop each other's experiment.
    """
    raw = (os.environ.get(ENV_PROFILING_CONTROL_DEPLOYMENT) or "").strip()
    if not raw:
        return DEFAULT_DEPLOYMENT
    if len(raw) > MAX_DEPLOYMENT_CHARS or _DEPLOYMENT_PATTERN.fullmatch(raw) is None:
        _report_refusal(raw)
        return DEFAULT_DEPLOYMENT
    return raw


def _report_refusal(raw: str) -> None:
    """Warn, once per refused value, that the configured name is not in use."""
    global _REPORTED_REFUSAL
    with _REPORT_LOCK:
        if raw == _REPORTED_REFUSAL:
            return
        _REPORTED_REFUSAL = raw
    logger.warning(
        "%s=%r is not a usable deployment name (at most %d characters of "
        "letters, digits and ._:-); commanding the %r namespace instead",
        ENV_PROFILING_CONTROL_DEPLOYMENT,
        raw[: 2 * MAX_DEPLOYMENT_CHARS],
        MAX_DEPLOYMENT_CHARS,
        DEFAULT_DEPLOYMENT,
        extra={
            "event": "agent_profiling_deployment_refused",
            "deployment": DEFAULT_DEPLOYMENT,
        },
    )
