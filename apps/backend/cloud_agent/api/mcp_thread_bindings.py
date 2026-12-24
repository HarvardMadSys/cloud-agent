"""Thread-level MCP bindings and their revision-fenced writes."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.api.mcp_connections_shared import (
    CapabilityView,
    _bad_request,
    _capability_payload,
    _capability_view,
    _McpConnectionsStorage,
    _not_found,
    _require_store,
)
from cloud_agent.application.mcp_binding_selection import prepare_bindings
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.models import ConnectionStatus, ExecutionLocation, ToolPolicy
from cloud_agent.mcp.registry import binding_from_row, resolve_connection
from cloud_agent.schemas.mcp import McpBindingInput  # noqa: TC001 — FastAPI resolves it.

logger = get_logger(__name__)

router = APIRouter(prefix="/v1/agent/mcp", tags=["agent-mcp"])


class BindingResponse(BaseModel):
    """What one session is currently allowed to use."""

    connection_id: int
    connection_label: str
    #: Calls of a ``sandbox`` program do not pass the relay, so no per-tool policy is offered.
    location: ExecutionLocation = ExecutionLocation.REMOTE
    alias: str
    enabled: bool
    selection_pending: bool
    available: bool
    error: str | None = None
    capabilities: list[CapabilityView] = Field(default_factory=list)
    tools: dict[str, ToolPolicy] = Field(default_factory=dict)
    resources: dict[str, ToolPolicy] = Field(default_factory=dict)
    prompts: dict[str, ToolPolicy] = Field(default_factory=dict)
    config_revision: int = 1
    authorization_epoch: int = 1
    capability_revision: int = 1
    policy_revision: int = 1


class BindingsResponse(BaseModel):
    """Every connection a session may use."""

    bindings: list[BindingResponse] = Field(default_factory=list)


class ReplaceBindingsRequest(BaseModel):
    """Replace a session's selection wholesale."""

    model_config = ConfigDict(extra="forbid")

    bindings: list[McpBindingInput] = Field(default_factory=list)


async def _require_thread(
    job_store: _McpConnectionsStorage, *, thread_id: str, user_id: str
) -> None:
    """Refuse a thread this user does not own."""
    thread = await job_store.conversation_queries.get_thread(thread_id)
    if thread is None or str(thread.get("user_id")) != user_id:
        raise _not_found("no such conversation")


@router.get("/threads/{thread_id}/bindings", response_model=BindingsResponse)
async def get_thread_bindings(
    thread_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> BindingsResponse:
    """What one session may use, and what each connection offers."""
    job_store = _require_store(store)
    await _require_thread(job_store, thread_id=thread_id, user_id=user["user_id"])
    return BindingsResponse(
        bindings=await _binding_views(job_store, thread_id=thread_id, user_id=user["user_id"])
    )


@router.put("/threads/{thread_id}/bindings", response_model=BindingsResponse)
async def replace_thread_bindings(
    thread_id: str,
    body: ReplaceBindingsRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> BindingsResponse:
    """Replace explicit conversation overrides."""
    return await _save_thread_bindings(thread_id, body, user, store, merge=False)


@router.put("/threads/{thread_id}/bindings/{connection_id}", response_model=BindingsResponse)
async def update_thread_binding(
    thread_id: str,
    connection_id: int,
    body: McpBindingInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> BindingsResponse:
    """Change one server without overwriting another server's rules."""
    if body.connection_id != connection_id:
        raise _bad_request("the connection id does not match the requested server")
    return await _save_thread_bindings(
        thread_id, ReplaceBindingsRequest(bindings=[body]), user, store, merge=True
    )


async def _save_thread_bindings(
    thread_id: str,
    body: ReplaceBindingsRequest,
    user: dict[str, Any],
    store: _McpConnectionsStorage | None,
    *,
    merge: bool,
) -> BindingsResponse:
    """Replace a session's selection."""
    job_store = _require_store(store)
    await _require_thread(job_store, thread_id=thread_id, user_id=user["user_id"])
    # Without the defaults: a server left out of a whole selection would be turned off by it.
    rows = await job_store.mcp.list_mcp_bindings(thread_id=thread_id, add_defaults=merge)
    reserved: list[tuple[int, str]] = []
    if merge:
        changed = {item.connection_id for item in body.bindings}
        reserved = [
            (int(row["connection_id"]), str(row["alias"]))
            for row in rows
            if int(row["connection_id"]) not in changed
        ]
    prepared = await prepare_bindings(
        job_store.mcp,
        body.bindings,
        user_id=user["user_id"],
        require_usable=False,
        reserved=reserved,
        held={
            int(row["connection_id"]): binding_from_row({**row, "thread_id": thread_id})
            for row in rows
        },
    )
    await job_store.mcp.replace_mcp_bindings(thread_id=thread_id, bindings=prepared, merge=merge)
    logger.info(
        "agent_mcp_bindings_replaced",
        extra={"event": "agent_mcp_bindings_replaced", "thread_id": thread_id},
    )
    return BindingsResponse(
        bindings=await _binding_views(job_store, thread_id=thread_id, user_id=user["user_id"])
    )


async def _binding_views(
    job_store: _McpConnectionsStorage, *, thread_id: str, user_id: str
) -> list[BindingResponse]:
    """Render every binding on one thread, with what each connection offers."""
    rows = await job_store.mcp.list_mcp_bindings(thread_id=thread_id)
    views: list[BindingResponse] = []
    for row in rows:
        connection_row = await job_store.mcp.get_mcp_connection(
            connection_id=int(row["connection_id"]), user_id=user_id
        )
        if connection_row is None or connection_row.get("deleted_at") is not None:
            continue
        resolved = await resolve_connection(job_store.mcp, row=connection_row)
        snapshot = resolved.snapshot
        capabilities = (
            [
                _capability_view(_capability_payload(item), item.kind)
                for item in snapshot.all_capabilities()
            ]
            if snapshot
            else []
        )
        views.append(
            BindingResponse(
                connection_id=int(row["connection_id"]),
                connection_label=resolved.connection.label,
                location=resolved.connection.config.location,
                alias=str(row["alias"]),
                enabled=bool(row["enabled"]),
                selection_pending=bool(row.get("selection_pending", False)),
                available=resolved.usable
                and resolved.connection.status is not ConnectionStatus.ERROR,
                error=resolved.error or resolved.connection.error_detail,
                capabilities=capabilities,
                tools={
                    str(name): ToolPolicy(
                        str(rule.get("policy") if isinstance(rule, Mapping) else rule)
                    )
                    for name, rule in (row.get("rules") or {}).items()
                },
                resources={
                    str(k): ToolPolicy(str(v)) for k, v in (row.get("resource_rules") or {}).items()
                },
                prompts={
                    str(k): ToolPolicy(str(v)) for k, v in (row.get("prompt_rules") or {}).items()
                },
                config_revision=int(row["config_revision"]),
                authorization_epoch=int(row["authorization_epoch"]),
                capability_revision=int(row["capability_revision"]),
                policy_revision=int(row["policy_revision"]),
            )
        )
    return views
