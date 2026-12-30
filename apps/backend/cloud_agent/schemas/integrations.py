"""Source-control connections, repository creation, and integration status."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.source_control import (
    REPO_PATTERN,
    LoadStatus,
)


class GitHubConnectionResponse(BaseModel):
    """Which GitHub installations this user has connected."""

    connections: list[dict[str, Any]] = Field(default_factory=list)
    repos: list[str] = Field(default_factory=list)
    #: GitHub's install page, when the App is not on the user's own account yet.
    install_url: str | None = None


class CreateGitHubRepositoryRequest(BaseModel):
    """Create a personal GitHub repository without starting a conversation."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    description: str = Field("", max_length=350, pattern=r"^[^\x00]*$")
    private: bool = Field(True, strict=True)


class CreateGitHubRepositoryResponse(BaseModel):
    """The created repository and its separately checked Agent access."""

    repo: str = Field(..., pattern=REPO_PATTERN, max_length=140)
    web_url: str = Field(..., pattern=r"^https?://[^/]+/", max_length=2048)
    default_branch: str = Field(..., min_length=1, max_length=1024)
    accessible: bool


class SourceControlAccount(BaseModel):
    """Public identity metadata for a connected provider account."""

    id: str
    label: str
    web_url: str | None = None


class SourceControlRepository(BaseModel):
    """A provider-attested repository safe to render in the UI."""

    id: str
    name: str
    web_url: str | None = None


class WithheldRepositories(BaseModel):
    """An organization that keeps its repositories from the user until something changes there."""

    #: ``None`` where GitHub does not name it.
    organization: str | None = None
    #: ``single_sign_on``: the user signs in to it and connects again. ``ip_allow_list``: one of
    #: its owners allows this deployment's address. ``app_suspended``: it ends the suspension.
    reason: Literal["single_sign_on", "ip_allow_list", "app_suspended"]
    #: Where the user starts that sign-on, always under ``https://github.com/orgs/``.
    sign_on_url: str | None = None


class SourceControlProviderResponse(BaseModel):
    """Connection and capability status for one supported provider."""

    provider: Literal["github", "gitlab"]
    configured: bool
    connected: bool
    connect_url: str | None = None
    manage_url: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    accounts: list[SourceControlAccount] = Field(default_factory=list)
    repositories: list[SourceControlRepository] = Field(default_factory=list)
    error: str | None = None
    #: What ``error`` says of a connected account, for a client that words it itself:
    #: ``unreachable`` passes, and its ``repositories`` may lack some; ``reconnect`` does not.
    error_code: Literal["unreachable", "reconnect"] | None = None
    #: Why a connection that did not end by itself has to be made again: it was made while this
    #: deployment used another address for the provider.
    reconnect_reason: Literal["address_changed"] | None = None
    #: The provider is still listing ``repositories``: a later read finds more.
    repositories_reading: bool = False
    #: Why ``repositories`` lacks some although the provider answered.
    withheld: list[WithheldRepositories] = Field(default_factory=list)
    #: The deployment's side: ``unavailable`` is configured but not loaded, and being retried.
    #: Required, so no response can default to a state nobody checked.
    load_status: LoadStatus


class SourceControlIntegrationsResponse(BaseModel):
    """Everything the Integrations page shows the current user."""

    providers: list[SourceControlProviderResponse]


class OAuthConnectRequest(BaseModel):
    """Authorization callback values supplied by GitHub or GitLab."""

    code: str = Field(..., min_length=1, max_length=2048)
    state: str = Field(..., min_length=16, max_length=512)


class ConnectOutcomeRequest(BaseModel):
    """The state of an authorization whose connect answer did not arrive."""

    provider: Literal["github", "gitlab"]
    state: str = Field(..., min_length=16, max_length=512)


class ConnectOutcomeResponse(BaseModel):
    """What became of one authorization, whatever connections the user had before it."""

    #: Its connection is stored. False while the connect still runs, and after one that failed.
    saved: bool
    #: As the connect itself answers; empty for GitLab and until the connection is stored.
    connections: list[dict[str, Any]] = Field(default_factory=list)
    install_url: str | None = None


class RepoBranchesResponse(BaseModel):
    """Branches of one repository the caller is entitled to."""

    default: str | None = None
    branches: list[str] = Field(default_factory=list)
    #: The repository may have branches that ``branches`` leaves out.
    truncated: bool = False
