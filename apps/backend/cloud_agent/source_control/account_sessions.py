"""What the holder of one user's account lock may do with that account.

``Storage.source_control`` hands a session out with the lock, and its own methods hold the whole
contract of these. They run on the lock's connection. The repository's other operations are left
out because each would take a second one from the pool.
"""

from __future__ import annotations

from typing import Any, Protocol


class GitHubAccountSession(Protocol):
    """GitHub account operations bound to one serialized database connection."""

    async def connect_github_account(
        self,
        *,
        user_id: str,
        github_user_id: int,
        login: str,
        installations: list[dict[str, Any]],
        connected_to: str,
        access_token_ciphertext: str | None = None,
        access_expires_at: Any = None,
        refresh_token_ciphertext: str | None = None,
        refresh_expires_at: Any = None,
    ) -> None:
        """Record the GitHub account and make its installation grants exactly ``installations``."""
        ...

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the GitHub account this user connected, if any."""
        ...

    async def claim_github_token_refresh(
        self, *, user_id: str, lease_seconds: int, margin_seconds: int
    ) -> dict[str, Any] | None:
        """Take the lease to refresh an expiring token, or ``None`` if it is not ours."""
        ...

    async def store_github_tokens(
        self,
        *,
        user_id: str,
        refresh_generation: int,
        access_token_ciphertext: str,
        access_expires_at: Any,
        refresh_token_ciphertext: str | None,
        refresh_expires_at: Any,
    ) -> bool:
        """Write only if this generation's lease is still live, then release it."""
        ...

    async def clear_github_tokens(self, *, user_id: str, access_token_ciphertext: str) -> bool:
        """Forget a token GitHub no longer honours, unless it was replaced meanwhile."""
        ...

    async def disconnect_github_account(
        self,
        *,
        user_id: str,
    ) -> dict[str, Any] | None:
        """Atomically take and forget the current account and all of its grants."""
        ...


class GitLabAccountSession(Protocol):
    """GitLab account operations bound to one serialized database connection."""

    async def upsert_gitlab_connection(
        self,
        *,
        user_id: str,
        external_user_id: int,
        username: str,
        display_name: str | None,
        web_url: str | None,
        access_token_ciphertext: str,
        refresh_token_ciphertext: str,
        expires_at: Any,
    ) -> int:
        """Store one GitLab.com identity per platform user."""
        ...

    async def get_gitlab_connection(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the owning user's current GitLab connection, including encrypted tokens."""
        ...

    async def claim_gitlab_token_refresh(
        self,
        *,
        connection_id: int,
        user_id: str,
        lease_seconds: int,
        margin_seconds: int,
    ) -> dict[str, Any] | None:
        """Exclusively claim rotation of the current connection's expiring token."""
        ...

    async def update_gitlab_tokens(
        self,
        *,
        connection_id: int,
        user_id: str,
        refresh_generation: int,
        access_token_ciphertext: str,
        refresh_token_ciphertext: str,
        expires_at: Any,
    ) -> bool:
        """Rotate only while this owner holds the generation and its live lease."""
        ...

    async def delete_gitlab_connection(
        self, *, user_id: str, connection_id: int
    ) -> dict[str, Any] | None:
        """Atomically take and delete the current connection when its id matches."""
        ...
