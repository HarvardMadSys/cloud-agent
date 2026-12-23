"""Public MCP connection, binding, and integration models."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent_shared.storable_fields import DbBigint


class McpBindingInput(BaseModel):
    """One connection's use by a session: a map of capability to policy.

    A new session's ``mcp_bindings`` and a change to a session's selection both take it.
    A name that is absent is denied, as ``deny`` is. ``use_defaults`` turns the server on
    before its tools are known, and every tool it lists then asks first.
    """

    model_config = ConfigDict(extra="forbid")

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
