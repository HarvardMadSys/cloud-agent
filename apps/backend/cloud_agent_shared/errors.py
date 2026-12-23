"""The error the host's sandbox and the shared archive builders both raise."""

from __future__ import annotations


class SandboxError(Exception):
    """Raised when a sandbox cannot be created or configured."""


class SourceRefused(SandboxError):
    """A chat's repository or attached files cannot be imported; the message is for its owner.

    It names a limit or a file of the owner's own, and nothing Docker or the host said.
    """


class SandboxArchiveBlocked(SandboxError):
    """Raised when unflushed native history permanently forbids final archival."""
