"""How long to wait before trying again something that keeps failing."""

from __future__ import annotations


def doubling_backoff(first: float, longest: float, failures: int) -> float:
    """The wait after ``failures`` failures in a row.

    ``first`` after one, doubled for each further failure, and never more than
    ``longest``. The wait grows so that a retry stops hammering what keeps
    refusing it, and stops growing so that it keeps trying.
    """
    return min(first * 2.0 ** min(max(failures - 1, 0), 100), longest)


__all__ = ["doubling_backoff"]
