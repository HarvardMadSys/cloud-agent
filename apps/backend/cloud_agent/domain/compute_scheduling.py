"""What the compute worker reads of every server and its operations in one pass."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ComputeSchedulingSnapshot:
    """One inventory snapshot and its independently bounded operation histories."""

    allocations: list[dict[str, Any]]
    operations: dict[str, list[dict[str, Any]]]
    lifecycle_operations: dict[str, list[dict[str, Any]]]
    #: As ``Storage.compute_resources.taken_as_gone`` returns it, for every server.
    taken_as_gone: list[dict[str, Any]] = field(default_factory=list)
    #: Moves that are blocked and keep a replacement that may hold the last copy of a Host's files.
    kept_moves: list[dict[str, Any]] = field(default_factory=list)
    #: The servers that an ended move left with files of a ``host``: ``id``, ``host`` and ``since``.
    kept_copies: list[dict[str, Any]] = field(default_factory=list)
