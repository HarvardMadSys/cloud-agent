"""Which copy of an owner's vendor sign-in stands, when a chat gives one."""

from __future__ import annotations

from typing import Literal

#: ``unchanged``: held before, and since replaced or forgotten. ``stored``: takes the kept one's
#: place, or is it. ``signed_in``: the same, as a new sign-in. ``conflict``: another chat changed
#: the kept one since the copy's base. ``superseded``: the owner signed in or forgot after it.
CopyDecision = Literal["unchanged", "stored", "signed_in", "conflict", "superseded"]


def decide_copy(
    *,
    current: str | None,
    previous: list[str],
    last_signed_in_at: int,
    digest: str,
    base: str | None,
    signed_in_at: int | None,
) -> CopyDecision:
    """Decide a chat's copy ``digest`` against the owner's row.

    ``current`` is the kept copy's SHA-256, ``None`` for a forgotten one, and ``previous`` the
    copies before it. ``last_signed_in_at`` is when the owner last signed in or forgot, and
    ``signed_in_at`` when this copy's owner signed in, ``None`` for a refresh of a kept copy: whole
    seconds since 1970. ``base`` is the file the copy came from. For a new sign-in that is the file
    it was first sent as, and it still counts as new when that one never arrived.
    """
    if digest == current:
        return "stored"
    if digest in previous:
        return "unchanged"
    if base is not None and base == current:
        return "stored"
    if signed_in_at is None or base in previous:
        return "conflict"
    return "superseded" if signed_in_at < last_signed_in_at else "signed_in"
