"""Deployment capabilities returned to the task composer."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from cloud_agent.attachments.models import AttachmentLimits
from cloud_agent.goals.models import GoalLimits
from cloud_agent.schemas.mcp import (
    McpConnectionSummary,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.skills.models import SkillLimits
from cloud_agent.source_control.source_control_runtime import (
    LoadStatus,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.environment import environment_limits


class ModelEffortOffer(BaseModel):
    """Which reasoning levels one agent may run one connection model at.

    ``status`` is what the model's provider declared for the API this agent's
    plan calls: ``supported`` (``levels`` are the declared ones this agent's
    CLI can send, weakest first), ``unsupported`` (the provider declares none,
    or none this agent can send) or ``unknown`` (nothing the provider said
    settles it). Auto -- no level -- is always available and is not listed.
    """

    status: Literal["supported", "unsupported", "unknown"]
    levels: list[str] = Field(default_factory=list)
    #: Why, for ``unknown`` or an agent that cannot send a declared level:
    #: ``not_read``, ``listing_unavailable``, ``not_listed``, ``not_declared``,
    #: ``conflicting_declarations`` or ``agent_cannot_express``.
    reason: str = ""
    #: Which declaration it came from: ``anthropic_models_api``,
    #: ``models_listing_reasoning``, ``models_listing_effort`` or, on an owner's
    #: own subscription, ``subscription_vendor`` (the agent's vendor documents
    #: the levels); empty when none.
    source: str = ""


class ModelConnectionOption(BaseModel):
    """One of the owner's enabled model connections, as the composer offers it.

    Everything needed to offer its models, and which agents can run each one
    now; nothing about its key or its APIs.
    """

    id: str
    name: str
    #: Every listed model, in the owner's order.
    models: list[str]
    #: The listed models a task can run now, each with the agents that can run
    #: it: exactly what the execution gates accept. A model missing here is not
    #: verified, or no agent can use it.
    model_runtimes: dict[str, list[str]] = Field(default_factory=dict)
    #: For each model in ``model_runtimes``, per agent: the reasoning levels a
    #: task may choose besides Auto, and whether the provider declared them.
    model_efforts: dict[str, dict[str, ModelEffortOffer]] = Field(default_factory=dict)


class ProvidedModelNote(BaseModel):
    """What an administrator says about one provided model, for owners choosing one."""

    #: A few words about the model ("Fast"); empty when they gave none.
    description: str = ""
    #: Whether they recommend it.
    recommended: bool = False


class ProvidedModelPrice(BaseModel):
    """What a provided model costs the deployment, as its provider lists it."""

    input_price: int = Field(
        ...,
        description=(
            "The price of input tokens, in millionths of a US dollar per million tokens: "
            "2800000 is $2.80. Zero is a listed price of nothing."
        ),
    )
    output_price: int = Field(
        ...,
        description="The price of output tokens, reasoning included, in the same unit.",
    )


class ProvidedModelSource(BaseModel):
    """One connection the deployment provides, as the composer offers it to every owner.

    The same shape as an owner's own connection option. Only the models an
    agent can use are listed, in the order the provider lists them.
    """

    id: str
    name: str
    models: list[str]
    model_runtimes: dict[str, list[str]] = Field(default_factory=dict)
    model_efforts: dict[str, dict[str, ModelEffortOffer]] = Field(default_factory=dict)
    #: The prices the provider's listing gives each model; one it gives none
    #: for, or gives in a doubtful unit, is absent. The deployment pays them, not the owner.
    model_prices: dict[str, ProvidedModelPrice] = Field(default_factory=dict)
    #: The context size, in tokens, the provider's listing gives each model;
    #: one it gives none for is absent. An agent may use a smaller window.
    model_context_lengths: dict[str, int] = Field(default_factory=dict)
    #: The administrator's note on each listed model that has one.
    model_notes: dict[str, ProvidedModelNote] = Field(default_factory=dict)


class SubscriptionModelSource(BaseModel):
    """An agent this deployment lets an owner run on their own vendor subscription.

    The shape of a provided source, so the composer lists it beside them:
    ``id`` is ``sub_<runtime>``, ``name`` the account the owner signs in with
    (Claude, ChatGPT) and ``agent`` the agent's own name. Every model runs that
    one agent. ``model_efforts`` holds only a model whose agent sets a level
    apart from the model id and whose vendor documents its levels (Antigravity);
    every other model runs at Auto only. Whether the owner is signed in is
    known only inside a chat's sandbox; a turn that is not ends with
    ``subscription_sign_in_required``.
    """

    id: str
    name: str
    agent: str
    models: list[str]
    model_runtimes: dict[str, list[str]] = Field(default_factory=dict)
    model_efforts: dict[str, dict[str, ModelEffortOffer]] = Field(default_factory=dict)


class ModelSignInOffer(BaseModel):
    """A model provider this owner can sign in to for a key of their own.

    Offered while the deployment configures one and the owner has no
    connection that uses its Base URL. Signing in saves a new connection.
    """

    name: str
    base_url: str
    #: The provider makes the owner's account itself: setting up is one click
    #: here (``POST /v1/agent/model-sign-in/account``), with no trip to its page.
    creates_account: bool = False


class AgentConfigResponse(BaseModel):
    """What this deployment will actually accept, for the task composer.

    The composer used to show a repository, a branch, a runtime and a model as
    static labels while submitting different hardcoded values — so the UI
    described a job nobody was running. These are the real answers.
    """

    environment_limits: dict[str, Any] = Field(default_factory=environment_limits)
    skill_limits: SkillLimits = Field(default_factory=SkillLimits)
    attachment_limits: AttachmentLimits = Field(default_factory=AttachmentLimits)
    goal_limits: GoalLimits = Field(default_factory=GoalLimits)

    repos: list[str] = Field(
        default_factory=list,
        description="Repositories this deployment is entitled to work on. Empty means none.",
    )
    runtimes: list[str] = Field(default_factory=list, description="Runtime ids that can run here.")
    sign_in_only_runtimes: list[str] = Field(
        default_factory=list,
        description=(
            "The runtime ids among `runtimes` that run only on their owner's own vendor "
            "subscription: no model connection can run them, so they are listed only while "
            "a subscription offers them."
        ),
    )
    kept_sign_in_runtimes: list[str] = Field(
        default_factory=list,
        description=(
            "The runtime ids among `subscription_sources`' agents whose owner sign-in this "
            "deployment keeps across the owner's chats: the owner signs in once, in any "
            "chat, and the others start signed in."
        ),
    )
    plugin_runtimes: list[str] = Field(
        default_factory=list,
        description="Runtime ids that support plugins installed at sandbox initialization.",
    )
    model_connection_required: bool = Field(
        default=False,
        description=(
            "True while neither one of this owner's enabled model connections nor a "
            "connection the deployment provides has a model this owner can run: "
            "nothing can run on a connection until one is set up. An agent on the "
            "owner's own subscription (`subscription_sources`) does not count."
        ),
    )
    disabled_model_connections: int = Field(
        default=0,
        ge=0,
        description=(
            "How many of this owner's disabled model connections have a model this "
            "owner could run once enabled. While model_connection_required is true, "
            "the composer asks to enable one rather than to set up a new one."
        ),
    )
    runtime_reasoning_efforts: dict[str, list[str]] = Field(
        default_factory=dict,
        description=(
            "Effort levels each runtime can express, in its own vocabulary. A "
            "runtime absent here cannot express one at all."
        ),
    )
    mcp_connections: list[McpConnectionSummary] = Field(
        default_factory=list,
        description="MCP servers this deployment offers. Empty means none are configured.",
    )
    default_model: str | None = Field(
        default=None,
        description=(
            "The model a new task should start on: the one this owner's newest turn "
            "used, while its connection is enabled and still lists it. Null means "
            "the composer leaves its model control empty and asks."
        ),
    )
    model_connections: list[ModelConnectionOption] = Field(
        default_factory=list,
        description=(
            "This owner's enabled model connections, the only inference source. A "
            "model chosen from one is submitted with its `model_connection_id`."
        ),
    )
    provided_sources: list[ProvidedModelSource] = Field(
        default_factory=list,
        description=(
            "Connections this deployment provides to every admitted owner. A model "
            "chosen from one is submitted with the source's id as `model_connection_id`."
        ),
    )
    subscription_sources: list[SubscriptionModelSource] = Field(
        default_factory=list,
        description=(
            "Agents this deployment lets an owner run on their own vendor subscription, "
            "signed in inside the chat's sandbox. A model chosen from one is submitted with "
            "the source's id (`sub_<runtime>`) as `model_connection_id`, for that agent only. "
            "Its models are those the owner's agent listed when it last started on their "
            "sign-in, else the vendor's defaults."
        ),
    )
    model_connections_enabled: bool = Field(
        default=False,
        description="Whether this deployment lets owners add and run on their own connections.",
    )
    model_sign_in: ModelSignInOffer | None = Field(
        default=None,
        description=(
            "The model provider this owner can create or link an account at for a key of "
            "their own, saved as a new connection; absent when none is offered."
        ),
    )
    kept_models: bool = Field(
        default=False,
        description=(
            "Whether one of this owner's enabled connections is to the sign-in provider "
            "while the deployment's secret is set, so that the provider may keep models for "
            "this deployment that the connection could add: they are read at "
            "`/v1/agent/model-connections/kept-models`, and only then."
        ),
    )
    default_model_connection_id: str | None = Field(
        default=None,
        description=(
            "The connection `default_model` last ran on; set exactly when `default_model` is."
        ),
    )
    mcp_runtimes: list[str] = Field(
        default_factory=list,
        description=(
            "Runtime ids that can be given MCP servers. A runtime outside this list "
            "refuses a job that names any, rather than dropping them silently."
        ),
    )
    # Source control connection state. The composer is gated on this rather
    # than offering pickers that submit something else: with no App installed
    # there is no repository to work on, and a task box that looks ready is a
    # worse answer than one that says what is missing.
    #: Whether this user has done what this deployment asks before choosing a
    #: repository: connected GitHub where users can, or — with no connectable
    #: App — been given one by the allowlist. ``repos`` may still be empty; that
    #: is a connection without repository access, not a missing connection.
    github_connected: bool = False
    github_install_url: str | None = None
    #: Whether this deployment's GitHub App is working in this process. While it
    #: is ``unavailable`` — configured, but not loaded, and being retried — the
    #: composer says so instead of asking the user to connect or an
    #: administrator to set GitHub up, and ``github_connected`` is false.
    github_load_status: LoadStatus
