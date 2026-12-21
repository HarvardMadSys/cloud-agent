"""What an account has connected that holds a credential, as an administrator sees it.

One list for the account's admin page: the model keys it saved, the vendor
sign-ins kept for its chats, its GitHub and GitLab connections, its MCP
connections and its SSH servers. Each says what it is, where it goes, what
tells it apart without being it (an MCP key's two-and-two hint, an SSH key's
fingerprint), when it was added and, where a turn records it, when it was last
used. Never the credential: the read selects no secret column.

Nothing here revokes or changes anything. Withdrawing the account's access,
suspending or deleting it stops its work
(:mod:`cloud_agent.application.owner_termination`), after which nothing on
this list is used, since only a running turn or the owner's own request uses
one; the credentials stay stored until the account is erased.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

from cloud_agent.application.kept_logins import keeps_sign_in
from cloud_agent.application.mcp_connection_inputs import render_secret_hint
from cloud_agent_shared.kept_logins import keepable_vendor
from cloud_agent_shared.ssh_access import host_key_fingerprint
from cloud_agent_shared.subscriptions import subscription_source_id

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.ports.admin_queries import AdminCredentialQueries

CredentialKind = Literal["model_key", "kept_sign_in", "github", "gitlab", "mcp", "ssh_server"]


class _Storage(Protocol):
    admin_credentials: AdminCredentialQueries


def _entry(
    kind: CredentialKind,
    row_id: object,
    name: str,
    *,
    added_at: datetime | None,
    provider: str | None = None,
    identifier: str | None = None,
    enabled: bool = True,
    last_used_at: datetime | None = None,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": str(row_id),
        "name": name,
        "provider": provider,
        "identifier": identifier,
        "enabled": enabled,
        "added_at": added_at,
        "last_used_at": last_used_at,
    }


def _ssh_fingerprint(public_key: str) -> str | None:
    """The ``SHA256:`` fingerprint of an ``authorized_keys`` line, as ``ssh-keygen -l`` prints it."""
    parts = public_key.split()
    try:
        return host_key_fingerprint(parts[1]) if len(parts) >= 2 else None
    except ValueError:
        return None


def _mcp_identifier(row: dict[str, Any]) -> str | None:
    """A static key by its hint, an OAuth sign-in by the account it signed in as."""
    if row["auth_kind"] == "static":
        return render_secret_hint(row["hint"])
    if row["auth_kind"] == "oauth":
        return row["account_label"] or None
    return None


def _kept_sign_in(row: dict[str, Any], last: dict[str, datetime]) -> dict[str, Any]:
    runtime = row["runtime"]
    vendor = keepable_vendor(runtime)
    return _entry(
        "kept_sign_in",
        runtime,
        vendor.agent if vendor else runtime,
        provider=vendor.account if vendor else None,
        # Only while the deployment keeps that agent's sign-ins does a chat start with it.
        enabled=keeps_sign_in(runtime),
        # No row records when the sign-in was first kept: this is the current copy's.
        added_at=row["updated_at"],
        last_used_at=last.get(subscription_source_id(runtime)),
    )


async def connected_credentials(store: _Storage, *, account_id: str) -> list[dict[str, Any]]:
    """Everything ``account_id`` has connected that holds a credential, by kind, oldest first.

    ``last_used_at`` is the newest turn the account started on a model key, or
    on the agent's subscription for a kept sign-in. Nothing records when a
    GitHub, GitLab, MCP or SSH credential was last used: it is ``None`` there.
    """
    rows = await store.admin_credentials.account_credentials(account_id)
    last = {row["source"]: row["at"] for row in rows["last_turns"]}
    listed = [
        _entry(
            "model_key",
            row["id"],
            row["name"],
            provider=row["base_url"],
            enabled=bool(row["enabled"]),
            added_at=row["created_at"],
            last_used_at=last.get(row["id"]),
        )
        for row in rows["model_connections"]
    ]
    listed += [_kept_sign_in(row, last) for row in rows["kept_sign_ins"]]
    listed += [
        _entry("github", row["github_user_id"], row["login"], added_at=row["connected_at"])
        for row in rows["github"]
    ]
    listed += [
        _entry(
            "gitlab",
            row["id"],
            row["username"],
            provider=row["web_url"],
            added_at=row["created_at"],
        )
        for row in rows["gitlab"]
    ]
    listed += [
        _entry(
            "mcp",
            row["id"],
            row["label"],
            provider=row["url"],
            identifier=_mcp_identifier(row),
            enabled=bool(row["enabled"]) and row["status"] != "disabled",
            added_at=row["created_at"],
        )
        for row in rows["mcp"]
    ]
    listed += [
        _entry(
            "ssh_server",
            row["id"],
            row["name"],
            provider=f"{row['username']}@{row['address']}:{row['port']}",
            identifier=_ssh_fingerprint(row["public_key"]),
            added_at=row["created_at"],
        )
        for row in rows["ssh_servers"]
    ]
    return listed


__all__ = ["CredentialKind", "connected_credentials"]
