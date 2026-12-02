"""What every job read carries beyond the stored row, for in-memory stores.

The real store selects each job through ``JOB_SELECT``: it derives the
conversation's state (``CONVERSATION_STATE_SQL``) and reads the row's
``revision`` column, which defaults to 0. A fake that keeps its rows in a dict
adds the same through :func:`read_job`, so the response builder sees the shape
the database gives it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


def conversation_state(job: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> str:
    """``CONVERSATION_STATE_SQL`` over ``rows``.

    The conversation's running turn, else its latest queued one; with neither,
    ``failed`` when its latest turn failed and ``idle`` otherwise.
    """
    turns = [
        row
        for row in rows
        if row["thread_id"] == job["thread_id"] and row["user_id"] == job["user_id"]
    ] or [job]
    active = [turn for turn in turns if turn["state"] in ("queued", "running")]
    if active:
        first = min(
            active, key=lambda turn: (turn["state"] != "running", -int(turn.get("turn_no") or 1))
        )
        return str(first["state"])
    latest = max(turns, key=lambda turn: int(turn.get("turn_no") or 1))
    return "failed" if latest["state"] == "failed" else "idle"


def read_job(job: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """``job`` as a read returns it. A value the stored row already holds wins."""
    return {"conversation_state": conversation_state(job, rows), "revision": 0, **job}
