"""The names of a host's loops, by which the host reports whether each one works."""

from __future__ import annotations

from typing import Literal

#: The sandbox manager's loops that pass at least once a minute.
HostLoop = Literal[
    "network_guard",
    "lost_turns",
    "idle_sweep",
    "member_samples",
    "run_recorder",
    "checkpoint_retry",
    "terminal_reaper",
    "sign_in_reaper",
]
