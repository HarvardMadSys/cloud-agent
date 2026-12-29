"""Administrator routes for creating the deployment's GitHub App from the dashboard.

Neither route answers nor logs the code, the state or any of the App's secrets.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    log_admin_action,
    require_store,
    verify_admin_access,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.application.github_app_manifest import (
    MAX_NAME_CHARS,
    ManifestLimitReached,
    finish_manifest,
    start_manifest,
)

if TYPE_CHECKING:
    from cloud_agent.ports import AuditRepository, SettingsRepository, SourceControlRepository


class _Storage(Protocol):
    source_control: SourceControlRepository
    settings: SettingsRepository
    audit: AuditRepository


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent/source-control/github-app",
    tags=["admin"],
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


class GitHubAppManifestRequest(BaseModel):
    """The App to create: its name, who owns it, and who may install it."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=MAX_NAME_CHARS * 2)
    #: An organization's login; empty creates the App on the administrator's own account.
    organization: str = Field("", max_length=64)
    public: bool = True
    replace: bool = False


class GitHubAppManifestStart(BaseModel):
    """Post ``manifest`` as the form field of that name to ``action_url``."""

    action_url: str
    manifest: str


class GitHubAppManifestFinish(BaseModel):
    """What GitHub sent back to the setup page."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=1, max_length=256, repr=False)
    state: str = Field(..., min_length=1, max_length=512, repr=False)


class GitHubAppCreated(BaseModel):
    """The App this deployment now uses. No secret is answered."""

    app_id: int
    slug: str
    name: str
    owner: str
    html_url: str
    install_url: str
    coauthor: str
    revision: int


@router.post(
    "/manifest",
    response_model=GitHubAppManifestStart,
    responses={
        409: {"description": "A GitHub App is configured and `replace` was not set."},
        429: {"description": "The administrator started too many setups in the last hour."},
    },
)
async def start_github_app_manifest(
    body: GitHubAppManifestRequest,
    store: _Storage | None = Depends(get_storage),
    admin_id: str = Depends(verify_admin_access),
) -> GitHubAppManifestStart:
    """Start creating the App on GitHub; nothing is saved until GitHub sends the code back."""
    try:
        started = await start_manifest(
            require_store(store),
            admin_id=admin_id,
            name=body.name,
            organization=body.organization,
            public=body.public,
            replace=body.replace,
        )
    except ManifestLimitReached:
        raise typed_error(
            429,
            "github_app_manifest_rate_limited",
            "You started creating a GitHub App too many times in the last hour. Try again later.",
            **{"Retry-After": "3600"},
        ) from None
    return GitHubAppManifestStart(action_url=started.action_url, manifest=started.manifest)


@router.post("/manifest/finish", response_model=GitHubAppCreated, status_code=201)
async def finish_github_app_manifest(
    body: GitHubAppManifestFinish,
    request: Request,
    store: _Storage | None = Depends(get_storage),
    admin_id: str = Depends(verify_admin_access),
) -> GitHubAppCreated:
    """Exchange GitHub's code for the App's credentials and save them all at once."""
    storage = require_store(store)
    admin_ip = get_client_ip(request)
    created = await finish_manifest(
        storage, admin_id=admin_id, admin_ip=admin_ip, code=body.code, state=body.state
    )
    await log_admin_action(
        storage,
        admin_ip,
        "agent.source_control.github_app_created",
        details={
            "revision": created.revision,
            "app_id": created.app_id,
            "slug": created.slug,
            "owner": created.owner,
            "coauthor_set": bool(created.coauthor),
        },
        actor_id=admin_id,
    )
    return GitHubAppCreated(
        app_id=created.app_id,
        slug=created.slug,
        name=created.name,
        owner=created.owner,
        html_url=created.html_url,
        install_url=created.install_url,
        coauthor=created.coauthor,
        revision=created.revision,
    )
