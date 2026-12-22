"""The errors a live driver raises.

Kept apart from :mod:`cloud_agent_host.drivers`, which re-exports them, so
that :mod:`cloud_agent_host.native_process_input`, which the drivers build
on, can raise them without importing the drivers.
"""

from __future__ import annotations


class DriverError(Exception):
    """Raised when a driver cannot honour a request."""

    #: The models a CLI on its owner's sign-in listed before it failed to
    #: start, which its turn never got to report: the sandbox manager sends
    #: them with the failure (``LISTED_MODELS_HEADER``).
    listed_models: tuple[str, ...] = ()


class UnreadableLine(DriverError):
    """A line that may have ended the turn, or awaits an answer, could not be read."""


class StaleActivationWrite(DriverError):
    """A write was queued by an activation that no longer owns the process."""


class QuestionWriteRefused(DriverError):
    """A queued native answer lost its exact question authority before admission."""
