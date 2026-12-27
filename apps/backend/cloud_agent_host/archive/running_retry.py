"""A checkpoint that a retry is taking now, and the way to end it early."""

from __future__ import annotations

import threading

from cloud_agent_shared.errors import SandboxError


class CheckpointAbandoned(SandboxError):
    """A retry stopped because somebody needs the sandbox, or because this manager ends."""

    def __init__(self) -> None:
        super().__init__("the checkpoint's retry was abandoned")


class RunningRetry:
    """One retry of a stop's checkpoint, which gives way to whoever needs the sandbox.

    A stop takes its own checkpoint while it holds the sandbox, so nothing can change what is
    committed. A retry holds nothing: a start only abandons it and goes on. The retry then discards
    what it has, because a commit that was still running may have seen files of the new run.
    """

    def __init__(self) -> None:
        self._abandoned = threading.Event()

    def abandon(self) -> None:
        """Have the retry stop at its next step. Returns at once."""
        self._abandoned.set()

    @property
    def abandoned(self) -> bool:
        """Whether the retry has been told to stop."""
        return self._abandoned.is_set()

    def require(self) -> None:
        """Raise :class:`CheckpointAbandoned` once the retry has been told to stop."""
        if self._abandoned.is_set():
            raise CheckpointAbandoned

    def wait(self, seconds: float) -> None:
        """Sleep, but no longer than until the retry is told to stop, which raises."""
        self._abandoned.wait(seconds)
        self.require()
