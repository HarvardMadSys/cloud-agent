"""One turn's real process on a host that has no containers.

``python -m tests.support.turn_process`` takes the runner's own arguments and runs its own entry
point. The container and the preparation of its workspace are stand-ins. The process, its log and
each of its requests are the real ones.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import Mock, patch

from tests.unit.test_agent_runner import _stamp

from cloud_agent_host import runner
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.turn import group_reservation, shared_live_attempt, turn_child


def _prepared_workspace(attempt: Any) -> None:
    attempt.base_sha = "a" * 40
    attempt.reused_workspace = False


def main() -> int:
    """Run the turn on standard input."""
    backend = ContainerBackend(image="img")
    container = Mock(**{"sandbox_metadata.return_value": {}, "has_binary.return_value": True})
    attempt = shared_live_attempt._SharedLiveAttempt
    with (
        patch.multiple(
            backend, version_stamp=_stamp, preflight=Mock(), adopt_rules_verification=Mock()
        ),
        patch.object(turn_child, "build_backend_from_env", lambda: backend),
        patch.object(group_reservation, "ChatSandboxManager", Mock()),
        patch.multiple(
            shared_live_attempt,
            GitSourcePrefetch=Mock(),
            RetainedChatBackend=Mock(return_value=container),
            runtime_version_unavailable=Mock(return_value=None),
        ),
        patch.multiple(
            attempt, _prepare_workspace=_prepared_workspace, _capture_initial_archive=Mock()
        ),
    ):
        return runner.main()


if __name__ == "__main__":
    raise SystemExit(main())
