"""Deployment capabilities returned to the task composer."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from cloud_agent.schemas.attachments import AttachmentLimits
from cloud_agent.schemas.goals import GoalLimits
from cloud_agent.schemas.projects import NamedProjectResponse  # noqa: TC001
from cloud_agent.schemas.skills import SkillLimits
from cloud_agent.source_control.source_control_runtime import (
    LoadStatus,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)


class ModelEffortOffer(BaseModel):
    """Which reasoning levels one agent may run one connection model at; Auto is not listed."""

    status: Literal["supported", "unsupported", "unknown"]
    levels: list[str] = Field(default_factory=list)
    reason: str = ""


class ModelConnectionOption(BaseModel):
    """One of the owner's enabled model connections, as the composer offers it."""

    id: str
    name: str
    models: list[str]
    #: The models a task can run now, each with its agents: what the execution gates accept.
    model_runtimes: dict[str, list[str]] = Field(default_factory=dict)
    #: For each runnable model, per agent, the levels a task may choose besides Auto.
    model_efforts: dict[str, dict[str, ModelEffortOffer]] = Field(default_factory=dict)


class ProvidedModelNote(BaseModel):
    """What an administrator says about one provided model, for owners choosing one."""

    description: str = ""
    recommended: bool = False


class ProvidedModelPrice(BaseModel):
    """What a provided model costs the deployment, as its provider lists it."""

    input_price: int = Field(
        ..., description="In millionths of a US dollar per million input tokens: 2800000 is $2.80."
    )
    output_price: int = Field(
        ..., description="The price of output tokens, reasoning included, in the same unit."
    )


class ProvidedModelSource(BaseModel):
    """One connection the deployment provides, as the composer offers it to every owner."""

    id: str
    name: str
    models: list[str]
    model_runtimes: dict[str, list[str]] = Field(default_factory=dict)
    model_efforts: dict[str, dict[str, ModelEffortOffer]] = Field(default_factory=dict)
    #: The deployment pays these, not the owner; a model without a clear price is absent.
    model_prices: dict[str, ProvidedModelPrice] = Field(default_factory=dict)
    model_context_lengths: dict[str, int] = Field(default_factory=dict)
    model_notes: dict[str, ProvidedModelNote] = Field(default_factory=dict)


class SubscriptionModelSource(BaseModel):
    """An agent this deployment lets an owner run on their own vendor subscription.

    ``id`` is ``sub_<runtime>``. Whether the owner is signed in is known only inside a
    chat's sandbox.
    """

    id: str
    name: str
    agent: str
    models: list[str]
    model_runtimes: dict[str, list[str]] = Field(default_factory=dict)
    model_efforts: dict[str, dict[str, ModelEffortOffer]] = Field(default_factory=dict)


class ModelSignInOffer(BaseModel):
    """A model provider this owner can sign in to for a key, saved as a new connection."""

    name: str
    base_url: str
    #: The provider makes the owner's account itself, in one click.
    creates_account: bool = False


class AgentConfigResponse(BaseModel):
    """What this deployment will actually accept, for the task composer."""

    skill_limits: SkillLimits = Field(default_factory=SkillLimits)
    attachment_limits: AttachmentLimits = Field(default_factory=AttachmentLimits)
    goal_limits: GoalLimits = Field(default_factory=GoalLimits)

    repos: list[str] = Field(
        default_factory=list,
        description="Repositories this deployment is entitled to work on. Empty means none.",
    )
    repos_incomplete: bool = Field(
        False,
        description=(
            "Whether GitHub could not be asked for all of the connected user's repositories, so "
            "that one missing from `repos` may still be theirs."
        ),
    )
    repos_withheld: bool = Field(
        False,
        description=(
            "Whether `repos` is incomplete because an organization keeps its repositories back, by "
            "its single sign-on, its IP allow list or a suspended App. Waiting does not mend it; the integrations say "
            "which one and why."
        ),
    )
    repos_reading: bool = Field(
        False,
        description=(
            "Whether `repos` is incomplete only because GitHub is still listing the repositories: "
            "a later read finds more."
        ),
    )
    named_projects: list[NamedProjectResponse] = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
        description="Named multi-repository projects owned by the caller; omitted when empty.",
    )
    runtimes: list[str] = Field(default_factory=list, description="Runtime ids that can run here.")
    sign_in_only_runtimes: list[str] = Field(
        default_factory=list,
        description="Runtimes that run only on their owner's own vendor subscription.",
    )
    kept_sign_in_runtimes: list[str] = Field(
        default_factory=list,
        description="Runtimes whose owner sign-in this deployment keeps across chats.",
    )
    plugin_runtimes: list[str] = Field(
        default_factory=list,
        description="Runtime ids that support plugins installed at sandbox initialization.",
    )
    model_connection_required: bool = Field(
        default=False,
        description="True while no enabled or provided connection has a model this owner can run.",
    )
    disabled_model_connections: int = Field(
        default=0,
        ge=0,
        description="Disabled connections with a model this owner could run once enabled.",
    )
    runtime_reasoning_efforts: dict[str, list[str]] = Field(
        default_factory=dict, description="Effort levels each runtime can express."
    )
    default_model: str | None = Field(
        default=None,
        description="The newest turn's model while its connection still lists it; null means ask.",
    )
    model_connections: list[ModelConnectionOption] = Field(
        default_factory=list, description="This owner's enabled model connections."
    )
    provided_sources: list[ProvidedModelSource] = Field(
        default_factory=list,
        description="Connections this deployment provides to every admitted owner.",
    )
    subscription_sources: list[SubscriptionModelSource] = Field(
        default_factory=list,
        description="Agents an owner may run on their own vendor subscription.",
    )
    model_connections_enabled: bool = Field(
        default=False,
        description="Whether this deployment lets owners add and run on their own connections.",
    )
    model_sign_in: ModelSignInOffer | None = Field(
        default=None,
        description="The provider this owner can create or link an account at, if any.",
    )
    kept_models: bool = Field(
        default=False,
        description="Whether `/v1/agent/model-connections/kept-models` may have models to add.",
    )
    default_model_connection_id: str | None = Field(
        default=None, description="The connection `default_model` last ran on."
    )
    mcp_runtimes: list[str] = Field(
        default_factory=list,
        description="Runtimes that can be given MCP servers; others refuse a job that names any.",
    )
    goal_runtimes: list[str] = Field(
        default_factory=list,
        description="Runtimes that can work toward a goal; a goal on any other is refused.",
    )
    weather_enabled: bool = Field(
        default=False,
        description="Whether `GET /v1/agent/weather` may have weather for the mascot to show.",
    )
    vscode_enabled: bool = Field(
        default=False,
        description="Whether the web app offers to open a workspace in VS Code.",
    )
    vscode_extensions: list[str] = Field(
        default_factory=list,
        description="The VS Code extensions an owner may install: `publisher.name`, `publisher` or `*`.",
    )
    # The composer is gated on these.
    #: Whether this user connected GitHub or, with no connectable App, was given a repository
    #: by the allowlist. ``repos`` may still be empty.
    github_connected: bool = False
    github_install_url: str | None = None
    #: While ``unavailable`` (configured, being retried), ``github_connected`` is false.
    github_load_status: LoadStatus
