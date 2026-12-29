"""Loops for the runner (`cloud_agent.bootstrap.background_loops`)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.bootstrap.background_loops import BackgroundLoops, Loop

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine


def start_loop(
    loops: BackgroundLoops, name: str, work: Callable[[], Coroutine[Any, Any, Any]]
) -> None:
    """Start ``work`` as the loop called ``name``."""
    loop: Loop[None] = Loop(
        name=name, run=lambda _needs: work(), interval=None, stop_place=1, shares=None
    )
    loops.start(loop, None)


def loop_names(loops: BackgroundLoops) -> list[str]:
    """The loops that were started, in that order."""
    return [state.name for state in loops.states()]


async def end_loops(loops: BackgroundLoops) -> list[BaseException]:
    """Stop them all, and return what they raised."""
    errors: list[BaseException] = []
    await loops.end(errors, owner_cancelled=lambda: False)
    return errors
