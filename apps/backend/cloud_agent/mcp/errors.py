"""Errors the MCP control plane raises when a connection cannot be stored."""

from __future__ import annotations


class McpCredentialWriteRejected(Exception):
    """A credential write matched no row, so the connection inserted with it must roll back."""
