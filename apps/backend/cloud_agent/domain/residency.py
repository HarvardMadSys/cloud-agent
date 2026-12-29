"""Rules and vocabulary of a residency: which host holds a chat's member process."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class EndedResidencies:
    """What ending some residencies left for their hosts to do.

    ``released`` are processes to close: ``thread_id``, ``generation`` and ``host``.
    ``stopping`` are turns to interrupt, whose residency ends with them: ``thread_id``,
    ``job_id``, ``attempt_id`` and ``host``.
    """

    released: list[dict[str, Any]] = field(default_factory=list)
    stopping: list[dict[str, Any]] = field(default_factory=list)
