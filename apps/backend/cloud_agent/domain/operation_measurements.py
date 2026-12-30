"""Rules and vocabulary of the opt-in platform operation measurements."""

from __future__ import annotations

from typing import Literal

#: The four answers a write can have. ``"conflict"`` is the measurement id already
#: naming different contents; ``"run_conflict"`` the experiment id already naming a
#: different experiment. Neither is retryable.
MeasurementWriteResult = Literal["stored", "duplicate", "conflict", "run_conflict"]
