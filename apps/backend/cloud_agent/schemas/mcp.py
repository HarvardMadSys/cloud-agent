"""Public MCP connection, binding, and integration models."""

from __future__ import annotations

from pydantic import BaseModel, Field

from cloud_agent_shared.storable_fields import DbBigint


class McpBindingInput(BaseModel):
    """One connection's use by a session: a map of capability to policy.

    A name that is absent is denied. ``use_defaults`` turns the server on before its
    tools are known, and every tool it lists then asks first.
    """

    connection_id: DbBigint = Field(ge=1)
    alias: str | None = Field(
        default=None,
        max_length=40,
        description="Stable prefix for the tool names this connection contributes.",
    )
    tools: dict[str, str] = Field(default_factory=dict)
    resources: dict[str, str] = Field(default_factory=dict)
    prompts: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    use_defaults: bool = False


class McpBindingSummary(BaseModel):
    """Which connection a job used, by label rather than by address."""

    connection_id: int
    alias: str
    label: str = ""


class McpIntegrationResponse(BaseModel):
    """One catalogue MCP server, without credential or address, and the user's connection to it."""

    name: str
    label: str
    description: str = ""
    capabilities: list[str] = Field(default_factory=list)
    configured: bool = False
    connected: bool = False
    account_label: str | None = None
    connect_url: str | None = None
    #: Why an existing connection does not work, and what its owner has to do about it.
    error: str | None = None
