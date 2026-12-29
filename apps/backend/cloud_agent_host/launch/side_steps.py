"""Trusted steps of one launch that run while it goes on, all of them ended before its CLI starts."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Self

from cloud_agent_shared.log_context import carry

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType


class SideSteps:
    """Run steps beside a launch; leaving the block waits for every one of them.

    A step must not outlive its launch: the next one into the same slot runs the same steps, and
    a late one would undo its work.
    """

    def __init__(self) -> None:
        self._threads: list[threading.Thread] = []
        self._errors: list[BaseException] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if error is None:
            self.finish()
        else:
            # The launch failed already, and that is the error to report.
            self._join()

    def start(self, step: Callable[[], object]) -> None:
        """Run ``step`` beside the launch, or now when the host has no thread to spare."""

        def run() -> None:
            try:
                step()
            except BaseException as exc:
                self._errors.append(exc)

        thread = threading.Thread(target=carry(run), name="launch-side-step", daemon=True)
        try:
            thread.start()
        except RuntimeError:
            run()
        else:
            self._threads.append(thread)

    def finish(self) -> None:
        """Wait for every step started so far, and raise the first error one of them met."""
        self._join()
        if self._errors:
            errors, self._errors = self._errors, []
            raise errors[0]

    def _join(self) -> None:
        threads, self._threads = self._threads, []
        for thread in threads:
            thread.join()
