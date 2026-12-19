"""The deployment's own configuration, as the composer reads it.

One endpoint: which runtimes and models this deployment offers. It is
owner-authenticated because it describes the account's choices rather than the
deployment's secrets, and it reads MCP connections because the composer offers
them beside the model.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, Query

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import (
    get_github_app_state,
    get_storage,
)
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
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.registry import resolve_connection
from cloud_agent.profile.model_preference import resolve_connection_default
from cloud_agent.schemas import (
    AgentConfigResponse,
    McpConnectionSummary,
    ModelConnectionOption,
    ModelEffortOffer,
    ModelSignInOffer,
    ProvidedModelSource,
    SubscriptionModelSource,
)
from cloud_agent.schemas.model_preferences import ModelPreferenceView
from cloud_agent.source_control.entitlement import repos_for_user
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
        McpConnectionRepository,
        ModelConnectionRepository,
        OperatorModelRepository,
        SourceControlRepository as SourceControlPort,
        SubscriptionModelRepository,
    )


router = APIRouter(prefix="/v1/agent")

#: The moved handlers keep logging under the aggregator's logger name: the
#: deployment's log pipeline selects on ``cloud_agent.api.routes``, and a
#: relocation must not move this module's records to a logger nobody watches.
logger = get_logger("cloud_agent.api.routes")


class ModelPreferenceReader(Protocol):
    """Where an owner's newest turn ran, which a new task starts on."""

    async def get_model_preference(self, user_id: str) -> ModelPreferenceView:
        """The owner's newest turn's model and connection; empty when there is none."""
        ...


class _ConfigStorage(Protocol):
    """The capabilities the config endpoint reaches for."""

    conversation_commands: ConversationCommands
    conversation_queries: ConversationQueries
    mcp: McpConnectionRepository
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
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ConfigStorage | None = Depends(get_storage),
    github: GitHubAppState = Depends(get_github_app_state),
) -> AgentConfigResponse:
    """What this deployment will actually accept.

    The composer showed a repository, a branch, a runtime and a model as static
    labels while submitting different hardcoded values, so the UI described a
    job nobody was running. A picker has to be built from the same answers the
    create endpoint enforces, or it is decoration.

    Answers while the GitHub App is unavailable (the model connections,
    runtimes and MCP connections are all still true) and says so in
    ``github_load_status``.
    """
    if fresh and github.credentials is not None:
        github.credentials.forget_user(user["user_id"])
    # Independent sources can be read together.
    (
        (repos, github_account),
        mcp_connections,
        preference,
        model_connections,
        provided,
        listed,
    ) = await asyncio.gather(
        _repositories_and_account(store, github, user["user_id"]),
        _mcp_connections_for_user(store, user["user_id"]),
        _model_preference_for_user(store, user["user_id"]),
        _model_connections_for_user(store, user["user_id"]),
        _provided_sources(store),
        _listed_subscription_models(store, user["user_id"]),
    )
    # Agents the owner may run on their own vendor subscription: the
    # administrator's offer, with the models the owner's own CLI listed.
    subscriptions = subscription_sources(listed)
    if not model_connections_enabled():
        # Switched off: nothing is offered, so the control stays empty.
        model_connections = []
        provided = []
        subscriptions = []
    # One name, one source: a model the owner's own connection offers runs on
    # their key, and the deployment's copy of it is not listed for them.
    provided = without_own_models(provided, model_connections)
    # Where the owner's newest turn ran, whichever kind of source that was;
    # with no such source left, where this deployment starts a new owner.
    # A last turn on a provided model the owner has since put on their own
    # connection is not moved there: a source is never swapped for another of
    # the same model name, since the two bill different accounts.
    connection_default = resolve_connection_default(
        preference, [*model_connections, *provided, *subscriptions]
    ) or provided_default(provided)
    options = [_connection_option(row) for row in model_connections if row.get("enabled")]
    # Where the owner can create or link a provider account for a key: none
    # once one of their connections already uses that provider.
    offer = sign_in_offer(model_connections)
    sources = [ProvidedModelSource(**source) for source in provided]
    subscribed = [
        SubscriptionModelSource.model_validate(
            {key: value for key, value in source.items() if key != "enabled"}
        )
        for source in subscriptions
    ]
    if github.load_status == "unavailable":
        # The create endpoint answers 503 until the App is back, so a form that
        # looked ready would only fail on submit — whatever else is true.
        github_connected = False
    elif github_connect_configured(github.credentials):
        # Where users can connect their own GitHub, connecting comes first —
        # an operator-allowlisted repository does not stand in for it, and a
        # user whose installations cover no repository is still connected.
        # Repository access is its own state: ``repos`` is empty.
        #
        # And a connection is one GitHub can still be asked about as the user:
        # one whose token GitHub has refused has to be made again — the
        # composer's Connect does it.
        github_connected = bool(github_account and github_account.get("access_token_ciphertext"))
    else:
        # Nothing to connect to: the allowlist is the whole entitlement, and an
        # allowlisted public repository runs without a GitHub App at all (the
        # runner clones it anonymously).
        github_connected = bool(repos)
    # An agent that speaks no connection's protocol (Grok Build) runs only on
    # its owner's own sign-in: offered while that is, so the picker never
    # offers an agent nothing could run.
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
        repos=repos,
        runtimes=runtimes,
        # The composer keeps these to its own-subscription mode, apart from the
        # agents a connection runs.
        sign_in_only_runtimes=[runtime for runtime in runtimes if not runtime_protocol(runtime)],
        # Where an owner signs in once for all their chats, the sign-in
        # says so instead of asking again in every chat.
        kept_sign_in_runtimes=kept_sign_in_runtimes(),
        plugin_runtimes=supported_plugin_runtimes(),
        # An owner runs nothing until one of their own connections has a model
        # verified for some Agent; the composer then offers the way to set one
        # up instead of an empty picker that looks like an outage.
        # A connection the deployment provides counts too: with one, an
        # owner runs a task without setting anything up. The owner's own
        # subscription does not: the composer lists it in a mode of its own,
        # and the mode that runs on connections still needs one.
        model_connection_required=not (
            any(option.model_runtimes for option in options)
            or any(source.model_runtimes for source in sources)
        ),
        # A disabled connection that could run is one Enable away: the composer
        # says so instead of asking for a connection the owner already has.
        disabled_model_connections=sum(
            1 for row in model_connections if not row.get("enabled") and usable_runtimes(row)
        ),
        # What each runtime can express, in its own vocabulary.
        runtime_reasoning_efforts=runtime_reasoning_efforts(),
        # This user's connected servers, not the deployment's: same reason the
        # repository list above is theirs. Public fields only — McpConnectionSummary
        # has nowhere to put a URL or a credential, which is how it stays that
        # way.
        mcp_connections=[McpConnectionSummary(**entry) for entry in mcp_connections],
        # The picker's starting point: where the owner's newest turn ran, while
        # that connection still offers the model. Nothing otherwise.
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
        # Whether to ask what the sign-in provider keeps for this deployment:
        # only an owner with a connection it could be added to is ever asked.
        kept_models=bool(readable_connections(model_connections)),
        # The owner's own enabled connections, and beside them what the
        # deployment provides to this owner: the only models there are.
        model_connections=options,
        provided_sources=sources,
        subscription_sources=subscribed,
        mcp_runtimes=runtimes_supporting_mcp(),
        github_connected=github_connected,
        # OAuth starts on the signed-in integrations settings, so the server
        # issues state bound to this user. Never the App's own install URL:
        # it carries no such binding.
        github_install_url="/settings/integrations" if github.credentials is not None else None,
        github_load_status=github.load_status,
    )


async def _repositories_and_account(
    store: _ConfigStorage | None, github: GitHubAppState, user_id: str
) -> tuple[list[str], dict[str, Any] | None]:
    """Read repository entitlement before the GitHub account it can invalidate."""
    repos = await repos_for_user(
        user_id,
        store=None if store is None else store.source_control,
        app_credentials=github.credentials,
    )
    # Entitlement can clear a revoked user token. Reading the account after it
    # preserves the reconnect answer for that same request.
    account = (
        await store.source_control.get_github_account(user_id=user_id)
        if store is not None
        else None
    )
    return repos, account


async def _model_preference_for_user(
    store: _ConfigStorage | None, user_id: str
) -> ModelPreferenceView:
    """Where the owner's newest turn ran.

    A missing store answers an empty preference rather than failing the whole
    config read: a composer with no starting model is still a usable composer,
    and this is a preference, not an authorization. Every other read here
    already needs the store, so an ordinary database failure still surfaces as
    it always did.
    """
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


async def _mcp_connections_for_user(
    store: _ConfigStorage | None, user_id: str
) -> list[dict[str, Any]]:
    """The MCP connections *this user* has added, for the composer.

    Display metadata only. A connection's address and its credential never
    leave this process: the sandbox reaches a server through the relay, which
    is the entire reason resolution lives beside the relay rather than beside
    the picker. :class:`McpConnectionSummary` has no field either could land
    in, so that stays true without a filter at this call site.

    Unusable connections are listed with their reason rather than omitted. A
    picker that silently drops a server its owner is looking for is a bug
    report waiting to happen; one that says *this credential expired* is an
    instruction.
    """
    if store is None:
        return []
    rows = await store.mcp.list_mcp_connections(user_id=user_id)
    summaries: list[dict[str, Any]] = []
    for row in rows:
        resolved = await resolve_connection(store.mcp, row=row)
        snapshot = resolved.snapshot
        summaries.append(
            {
                "connection_id": int(row["id"]),
                "label": resolved.connection.label,
                "transport": resolved.connection.config.transport.value,
                "location": resolved.connection.config.location.value,
                "status": resolved.connection.status.value,
                "available": resolved.usable,
                "error": resolved.error,
                "account_label": row.get("account_label"),
                "tool_count": len(snapshot.tools) if snapshot else 0,
            }
        )
    return summaries
