"""How a member's git and ``gh`` reach GitHub through the GitHub relay.

The sandbox resolves ``github.com`` and ``api.github.com`` to the relay's tunnel on its own
bridge. A member holds only a placeholder (``agh.``) that GitHub refuses and the relay
exchanges for the owner's token; git gets it from ``gh auth git-credential`` through
invocation-only ``GIT_CONFIG_*`` settings that never touch the shared ``.git``.
"""

from __future__ import annotations

import os
from typing import Any, TypedDict

#: The PEM of this deployment's GitHub relay CA; set, the relay is in use.
RELAY_CA_FILE_ENV = "AGENT_SANDBOX_GITHUB_RELAY_CA_FILE"
#: The largest CA file read; a CA certificate is a couple of kilobytes.
_MAX_CA_BYTES = 64 * 1024


def relay_configured() -> bool:
    """Whether this host sends ``github.com`` to the GitHub relay."""
    return bool((os.environ.get(RELAY_CA_FILE_ENV) or "").strip())


def relay_ca_pem() -> str | None:
    """This deployment's relay CA certificate, or ``None`` with no relay configured."""
    path = (os.environ.get(RELAY_CA_FILE_ENV) or "").strip()
    if not path:
        return None
    with open(path, "rb") as handle:
        data = handle.read(_MAX_CA_BYTES + 1)
    if len(data) > _MAX_CA_BYTES or b"-----BEGIN CERTIFICATE-----" not in data:
        raise ValueError(f"{RELAY_CA_FILE_ENV} does not name a PEM certificate")
    return data.decode("ascii")


class ResidencyGitHubLaunch(TypedDict):
    """The GitHub fields of a resident launch that arrive with its residency."""

    github_credential: str
    git_author_name: str
    git_author_email: str
    git_coauthor: str


def residency_github_launch(
    repo: str | None,
    residency: dict[str, Any],
    *,
    has_repositories: bool = False,
) -> ResidencyGitHubLaunch:
    """A residency's owner identity, and its placeholder when the chat has any repository."""
    enabled = bool(repo) or has_repositories
    return ResidencyGitHubLaunch(
        github_credential=str(residency.get("github_credential") or "") if enabled else "",
        git_author_name=str(residency.get("git_author_name") or ""),
        git_author_email=str(residency.get("git_author_email") or ""),
        git_coauthor=str(residency.get("git_coauthor") or ""),
    )
