"""Run two sandbox commands that cannot see each other at once."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, TypeVar

from cloud_agent_shared.log_context import carry

if TYPE_CHECKING:
    from collections.abc import Callable

_Background = TypeVar("_Background")
_Foreground = TypeVar("_Foreground")


def run_beside(
    background: Callable[[], _Background],
    foreground: Callable[[], _Foreground],
    *,
    name: str,
) -> tuple[_Background, _Foreground]:
    """Run ``background`` on a worker thread while ``foreground`` runs on this one.

    The worker is joined however the foreground ends. When both fail, the
    worker's error is raised, chained to the foreground's. A host with no thread
    to spare runs both here, in turn.
    """
    outcome: list[tuple[bool, Any]] = []

    def work() -> None:
        try:
            outcome.append((True, background()))
        except BaseException as exc:
            outcome.append((False, exc))

    worker = threading.Thread(target=carry(work), name=name, daemon=True)
    try:
        worker.start()
    except RuntimeError:
        return background(), foreground()
    try:
        value = foreground()
    finally:
        worker.join()
        succeeded, result = outcome[0]
        if not succeeded:
            raise result
    return result, value
