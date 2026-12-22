"""The errors a live driver raises, importable without the drivers."""

from __future__ import annotations


class DriverError(Exception):
    """Raised when a driver cannot honour a request."""

    #: What a CLI on its owner's sign-in listed before it failed to start, sent on with the
    #: failure (``LISTED_MODELS_HEADER``).
    listed_models: tuple[str, ...] = ()


class UnreadableLine(DriverError):
    """A line that may have ended the turn, or awaits an answer, could not be read."""


class StaleActivationWrite(DriverError):
    """A write was queued by an activation that no longer owns the process."""


class QuestionWriteRefused(DriverError):
    """A queued native answer lost its exact question authority before admission."""
