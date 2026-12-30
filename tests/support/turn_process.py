"""One turn's real process on a host that has no containers.

``python -m tests.support.turn_process`` takes the runner's own arguments and runs its own entry
point. The container and the preparation of its workspace are stand-ins. The process, its log and
each of its requests are the real ones.
"""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock, patch

from tests.unit.test_agent_runner import _stamp

from cloud_agent_host import runner
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.turn import group_reservation, shared_live_attempt, turn_child
from cloud_agent_host.turn.startup_requests import HandBack
from cloud_agent_shared.git.source_cancellation import SourcePreparationCancelled

if TYPE_CHECKING:
    from collections.abc import Iterator

ENV_HOLD = "TURN_PROCESS_HOLD"
_WAIT_S = 60.0
#: How often a held turn renews its lease, and so hears of a Stop. A host's turns do each 30 s.
HELD_HEARTBEAT_S = 0.2


class HeldTurn:
    """The preparation of an attempt's workspace, from the test's side: it waits to be told on.

    Like the import of a checkout, it also ends when the turn is stopped or its lease is lost.
    """

    def __init__(self, folder: Path, attempt_id: int) -> None:
        self._folder = folder / str(attempt_id)
        self._folder.mkdir(parents=True, exist_ok=True)

    def is_preparing(self) -> bool:
        """Whether the turn has got to the preparation."""
        return (self._folder / "preparing").exists()

    def go_on(self) -> None:
        """End the preparation, and let the turn run."""
        self._then("go on")

    def hand_back(self) -> None:
        """Have the turn go back to the queue."""
        self._then("hand back")

    def _then(self, what: str) -> None:
        told = self._folder / "told"
        told.write_text(what)
        told.rename(self._folder / "then")


def _held(attempt: Any, folder: Path) -> None:
    folder = folder / str(attempt.job.attempt_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "preparing").touch()
    ends_at = time.monotonic() + _WAIT_S
    while not (folder / "then").exists():
        if attempt._cancelled():
            raise SourcePreparationCancelled("the turn is over")
        assert time.monotonic() < ends_at, "the test does not say what is next"
        time.sleep(0.01)
    if (folder / "then").read_text() == "hand back":
        raise HandBack("sandbox_busy", "sandbox busy")


@contextlib.contextmanager
def _heartbeats() -> Iterator[None]:
    if ENV_HOLD not in os.environ:
        yield
        return
    with patch.object(turn_child, "HEARTBEAT_INTERVAL_S", HELD_HEARTBEAT_S):
        yield


def _prepared_workspace(attempt: Any) -> None:
    if folder := os.environ.get(ENV_HOLD):
        _held(attempt, Path(folder))
    attempt.base_sha = "a" * 40
    attempt.reused_workspace = False


def main() -> int:
    """Run the turn on standard input."""
    backend = ContainerBackend(image="img")
    container = Mock(**{"sandbox_metadata.return_value": {}, "has_binary.return_value": True})
    attempt = shared_live_attempt._SharedLiveAttempt
    with (
        patch.multiple(backend, version_stamp=_stamp, adopt_rules_verification=Mock()),
        patch.object(turn_child, "preflight", Mock()),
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
        _heartbeats(),
    ):
        return runner.main()


if __name__ == "__main__":
    raise SystemExit(main())
