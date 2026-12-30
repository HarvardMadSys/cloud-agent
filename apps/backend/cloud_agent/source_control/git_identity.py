"""Who a conversation's commits belong to: its owner, with the agent as co-author."""

from __future__ import annotations

from typing import Any, Protocol

from cloud_agent.settings import setting_env
from cloud_agent.tokens import mint_residency_github_token


class _GitHubAccounts(Protocol):
    """What this module asks of ``Storage.source_control``."""

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None: ...


async def residency_github_fields(
    source_control: _GitHubAccounts, thread_id: str, residency: dict[str, Any]
) -> dict[str, str]:
    """What a residency's process gets for GitHub: its relay placeholder and git identity.

    The placeholder is not a GitHub credential: the GitHub relay exchanges it
    for the owner's token while this residency serves a running turn.
    """
    return {
        "github_credential": mint_residency_github_token(
            thread_id=thread_id, residency_generation=int(residency["generation"])
        ),
        **await git_identity(source_control, str(residency["user_id"])),
    }


async def git_identity(source_control: _GitHubAccounts, user_id: str) -> dict[str, str]:
    """The owner as their commits' author, and the agent as its co-author.

    GitHub assigns the account this noreply address, so it shows the owner's
    name on the agent's commits.
    """
    account = await source_control.get_github_account(user_id=user_id)
    identity = {"git_coauthor": (setting_env("AGENT_GITHUB_COAUTHOR") or "").strip()}
    if account and account.get("login") and account.get("github_user_id"):
        login = str(account["login"])
        identity["git_author_name"] = login
        identity["git_author_email"] = (
            f"{int(account['github_user_id'])}+{login}@users.noreply.github.com"
        )
    return identity
