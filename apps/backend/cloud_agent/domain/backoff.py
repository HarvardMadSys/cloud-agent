"""How long to wait before trying again something that keeps failing."""

from __future__ import annotations


def doubling_backoff(first: float, longest: float, failures: int) -> float:
    """The wait after ``failures`` in a row: ``first``, doubled each time up to ``longest``."""
    return min(first * 2.0 ** min(max(failures - 1, 0), 100), longest)
