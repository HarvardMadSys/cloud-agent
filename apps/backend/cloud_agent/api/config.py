"""The deployment's own configuration, as the composer reads it."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, Query, Response

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import (
    get_github_app_state,
    get_storage,
)
from cloud_agent.api.projects import _project_response
from cloud_agent.application.kept_logins import kept_sign_in_runtimes
from cloud_agent.application.kept_models import readable_connections
from cloud_agent.application.model_connection_status import model_efforts, usable_runtimes
from cloud_agent.application.model_connections import model_connections_enabled
from cloud_agent.application.model_sign_in import sign_in_offer
from cloud_agent.application.operator_models import (
    provided_default,
    provided_sources,
    without_own_models,
)
from cloud_agent.application.subscriptions import subscription_sources
from cloud_agent.application.weather import weather_enabled
from cloud_agent.goals.models import GOAL_REPORT_RUNTIMES
from cloud_agent.logging_utils import get_logger
from cloud_agent.profile.model_preference import resolve_connection_default
from cloud_agent.schemas.config import (
    AgentConfigResponse,
    ModelConnectionOption,
    ModelEffortOffer,
    ModelSignInOffer,
    ProvidedModelSource,
    SubscriptionModelSource,
)
from cloud_agent.schemas.model_preferences import ModelPreferenceView
from cloud_agent.settings import boolean_setting, text_setting
from cloud_agent.source_control.entitlement import ListedRepositories, list_repositories
from cloud_agent.source_control.source_control import github_connect_configured
from cloud_agent.source_control.source_control_runtime import (
    GitHubAppState,  # noqa: TC001 — FastAPI resolves it.
)
from cloud_agent_shared.model_connections import runtime_protocol
from cloud_agent_shared.plugins import supported_plugin_runtimes
from cloud_agent_shared.runtime_catalog import (
    registered_runtimes,
    runtime_reasoning_efforts,
    runtimes_supporting_mcp,
)

if TYPE_CHECKING:
    from cloud_agent.ports import (
        ConversationCommands,
        ConversationQueries,
        ModelConnectionRepository,
        OperatorModelRepository,
        SourceControlRepository as SourceControlPort,
        SubscriptionModelRepository,
    )


def _no_store(response: Response) -> None:
    """The owner's repositories and models are read again each time, and never kept."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/v1/agent", dependencies=[Depends(_no_store)])

logger = get_logger("cloud_agent.api.routes")

#: How long the answer waits for GitHub to list the user's repositories: New task starts nothing
#: while it reads this.
_LISTING_WAIT_S = 5.0


class ModelPreferenceReader(Protocol):
    """Where an owner's newest turn ran, which a new task starts on."""

    async def get_model_preference(self, user_id: str) -> ModelPreferenceView:
        """The owner's newest turn's model and connection; empty when there is none."""
        ...


class _ConfigStorage(Protocol):
    """The capabilities the config endpoint reaches for."""

    conversation_commands: ConversationCommands
    conversation_queries: ConversationQueries
    model_connections: ModelConnectionRepository
    model_preferences: ModelPreferenceReader
    operator_models: OperatorModelRepository
    source_control: SourceControlPort
    subscription_models: SubscriptionModelRepository


@router.get("/config", response_model=AgentConfigResponse)
async def get_agent_config(
    fresh: bool = Query(
        False,
        description=(
            "Ask GitHub again for this user's repositories instead of reusing the "
            "last minute's answer — for a repository just given to the App."
        ),
    ),
    retry: bool = Query(
        False,
        description=(
            "Ask GitHub again if it just failed to list this user's repositories, or withheld some. "
            "Without it, a failure answers for half a minute, so that a read that waits for a "
            "listing sees it, and a list with some withheld for as long as a whole one."
        ),
    ),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ConfigStorage | None = Depends(get_storage),
    github: GitHubAppState = Depends(get_github_app_state),
) -> AgentConfigResponse:
    """What this deployment will actually accept."""
    if fresh and github.credentials is not None:
        github.credentials.forget_user(user["user_id"])
    elif retry and github.credentials is not None:
        github.credentials.retry_listing(user["user_id"])
    (
        (listed_repos, github_account),
        named_projects,
        preference,
        model_connections,
        provided,
        listed,
    ) = await asyncio.gather(
        _repositories_and_account(store, github, user["user_id"]),
        _named_projects_for_user(store, user["user_id"]),
        _model_preference_for_user(store, user["user_id"]),
        _model_connections_for_user(store, user["user_id"]),
        _provided_sources(store),
        _listed_subscription_models(store, user["user_id"]),
    )
    subscriptions = subscription_sources(listed)
    if not model_connections_enabled():
        model_connections = []
        provided = []
        subscriptions = []
    # One name, one source: a model the owner's own connection offers runs on their key.
    provided = without_own_models(provided, model_connections)
    # Where the owner's newest turn ran, else where this deployment starts a new owner. A last
    # turn on a provided model is not moved to the owner's own connection: the two bill
    # different accounts.
    connection_default = resolve_connection_default(
        preference, [*model_connections, *provided, *subscriptions]
    ) or provided_default(provided)
    options = [_connection_option(row) for row in model_connections if row.get("enabled")]
    offer = sign_in_offer(model_connections)
    sources = [ProvidedModelSource(**source) for source in provided]
    subscribed = [
        SubscriptionModelSource.model_validate(
            {key: value for key, value in source.items() if key != "enabled"}
        )
        for source in subscriptions
    ]
    if github.load_status == "unavailable":
        # The create endpoint answers 503 until the App is back.
        github_connected = False
    elif github_connect_configured(github.credentials):
        # Where users can connect their own GitHub, connecting comes first. A connection whose
        # token GitHub has refused, or this deployment cannot read, has to be made again.
        github_connected = not listed_repos.reconnect and bool(
            github_account and github_account.get("access_token_ciphertext")
        )
    else:
        # Nothing to connect to: the allowlist is the whole entitlement.
        github_connected = bool(listed_repos.names)
    # An agent that speaks no connection's protocol (Grok Build) runs only on its owner's own
    # sign-in.
    signed_in = {
        runtime
        for source in subscribed
        for runtimes in source.model_runtimes.values()
        for runtime in runtimes
    }
    runtimes = [
        runtime
        for runtime in registered_runtimes()
        if runtime_protocol(runtime) or runtime in signed_in
    ]
    return AgentConfigResponse(
        repos=listed_repos.names,
        repos_incomplete=github_connected and not listed_repos.complete,
        repos_reading=github_connected and listed_repos.reading,
        repos_withheld=github_connected and bool(listed_repos.withheld),
        named_projects=named_projects,
        runtimes=runtimes,
        sign_in_only_runtimes=[runtime for runtime in runtimes if not runtime_protocol(runtime)],
        kept_sign_in_runtimes=kept_sign_in_runtimes(),
        plugin_runtimes=supported_plugin_runtimes(),
        # The owner's own subscription does not count: the composer lists it in a mode of its
        # own, and the mode that runs on connections still needs one.
        model_connection_required=not (
            any(option.model_runtimes for option in options)
            or any(source.model_runtimes for source in sources)
        ),
        # One Enable away, so the composer says so.
        disabled_model_connections=sum(
            1 for row in model_connections if not row.get("enabled") and usable_runtimes(row)
        ),
        runtime_reasoning_efforts=runtime_reasoning_efforts(),
        default_model=connection_default[0] if connection_default else None,
        default_model_connection_id=connection_default[1] if connection_default else None,
        model_connections_enabled=model_connections_enabled(),
        model_sign_in=(
            ModelSignInOffer(
                name=offer.name,
                base_url=offer.base_url,
                creates_account=offer.creates_account,
            )
            if offer
            else None
        ),
        kept_models=bool(readable_connections(model_connections)),
        model_connections=options,
        provided_sources=sources,
        subscription_sources=subscribed,
        mcp_runtimes=runtimes_supporting_mcp(),
        goal_runtimes=sorted(GOAL_REPORT_RUNTIMES),
        weather_enabled=weather_enabled(),
        vscode_enabled=boolean_setting("vscode_enabled"),
        vscode_extensions=[
            name.strip() for name in text_setting("vscode_extensions").split(",") if name.strip()
        ],
        github_connected=github_connected,
        # Never the App's own install URL: it carries no state bound to this user.
        github_install_url="/settings/integrations" if github.credentials is not None else None,
        github_load_status=github.load_status,
    )


async def _repositories_and_account(
    store: _ConfigStorage | None, github: GitHubAppState, user_id: str
) -> tuple[ListedRepositories, dict[str, Any] | None]:
    """Read repository entitlement before the GitHub account it can invalidate."""
    repos = await list_repositories(
        user_id,
        store=None if store is None else store.source_control,
        app_credentials=github.credentials,
        wait_s=_LISTING_WAIT_S,
    )
    # Read after entitlement, which can clear a revoked user token.
    account = (
        await store.source_control.get_github_account(user_id=user_id)
        if store is not None
        else None
    )
    return repos, account


async def _model_preference_for_user(
    store: _ConfigStorage | None, user_id: str
) -> ModelPreferenceView:
    """Where the owner's newest turn ran; empty without a store."""
    if store is None:
        return ModelPreferenceView()
    return await store.model_preferences.get_model_preference(user_id)


def _connection_option(row: dict[str, Any]) -> ModelConnectionOption:
    """One enabled connection as the composer offers it, with each model's usable agents."""
    return ModelConnectionOption(
        id=row["id"],
        name=row["name"],
        models=list(row["models"]),
        model_runtimes=usable_runtimes(row),
        model_efforts={
            model: {runtime: ModelEffortOffer(**offer) for runtime, offer in offers.items()}
            for model, offers in model_efforts(row).items()
        },
    )


async def _model_connections_for_user(
    store: _ConfigStorage | None, user_id: str
) -> list[dict[str, Any]]:
    """The owner's live connections; none without a store, like the other reads."""
    if store is None:
        return []
    return await store.model_connections.list_model_connections(user_id=user_id)


async def _provided_sources(store: _ConfigStorage | None) -> list[dict[str, Any]]:
    """What the deployment provides to every owner; none without a store."""
    if store is None:
        return []
    return await provided_sources(store.operator_models)


async def _listed_subscription_models(
    store: _ConfigStorage | None, user_id: str
) -> dict[str, tuple[str, ...]]:
    """The models this owner's own CLIs listed, by runtime; none without a store."""
    if store is None:
        return {}
    return await store.subscription_models.listed_models(user_id=user_id)


async def _named_projects_for_user(store: _ConfigStorage | None, user_id: str) -> list[Any]:
    """The owner's active named projects; none when the store does not carry them."""
    projects = getattr(store, "projects", None)
    list_fn = getattr(projects, "list_named_projects", None)
    if list_fn is None:
        return []
    return [_project_response(row) for row in await list_fn(user_id=user_id)]
