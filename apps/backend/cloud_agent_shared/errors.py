"""The error the host's sandbox and the shared archive builders both raise."""

from __future__ import annotations


class SandboxError(Exception):
    """Raised when a sandbox cannot be created or configured."""


class SandboxArchiveBlocked(SandboxError):
    """Raised when unflushed native history permanently forbids final archival."""
