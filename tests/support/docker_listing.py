"""``docker container ls`` and a failing ``docker container inspect``, as Docker answers them."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_GENERATION_LABEL,
    CHAT_NAMESPACE_LABEL,
    CHAT_PROBE_LABEL,
    CHAT_SANDBOX_ID_LABEL,
    ENVIRONMENT_TEST_LABEL,
    EPHEMERAL_SIGN_IN_LABEL,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


def listed_row(container_id: str, name: str, labels: Mapping[str, str]) -> str:
    """The line ``ls`` prints for one container in the format the manager asks for."""
    return json.dumps(
        {
            "id": container_id,
            "name": name.removeprefix("/"),
            "namespace": labels.get(CHAT_NAMESPACE_LABEL, ""),
            "probe": labels.get(CHAT_PROBE_LABEL, ""),
            "sandbox_id": labels.get(CHAT_SANDBOX_ID_LABEL, ""),
            "generation": labels.get(CHAT_GENERATION_LABEL, ""),
            "environment_test": labels.get(ENVIRONMENT_TEST_LABEL, ""),
            "subscription_sign_in": labels.get(EPHEMERAL_SIGN_IN_LABEL, ""),
        }
    )


def damaged(container_id: str) -> str:
    """What the daemon says of a container whose layer an unclean power-off damaged."""
    return f"Error response from daemon: RWLayer of container {container_id} is unexpectedly nil"


def failing_inspects(
    run: Callable[..., subprocess.CompletedProcess[str]], errors: Mapping[str, str]
) -> Callable[..., subprocess.CompletedProcess[str]]:
    """``run``, with a Docker that fails to inspect each container id in ``errors``.

    ``errors`` is read at each call, and its keys are what the daemon knows the container by. As
    Docker does, it answers for the others and prints the failed one's error, exiting non-zero.
    """

    def inspecting(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        failed = [ref for ref in argv[3:] if ref in errors]
        if argv[1:3] != ["container", "inspect"] or not failed:
            return run(argv, **kwargs)
        rest = [ref for ref in argv[3:] if ref not in errors]
        answered = run([*argv[:3], *rest], **kwargs) if rest else None
        stderr = "\n".join([*(errors[ref] for ref in failed), answered.stderr if answered else ""])
        return subprocess.CompletedProcess(argv, 1, answered.stdout if answered else "[]", stderr)

    return inspecting
