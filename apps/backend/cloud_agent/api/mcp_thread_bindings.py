"""Thread-level MCP bindings and their revision-fenced writes."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api._task_ids import ThreadOfTask  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api.deps import get_storage
from cloud_agent.api.mcp_connections_shared import (
    CapabilityView,
    _bad_request,
    _capability_view,
    _not_found,
    _require_store,
)
from cloud_agent.application.integrations.mcp_binding_selection import prepare_bindings
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.models import CapabilityKind, ConnectionStatus, ExecutionLocation, ToolPolicy
from cloud_agent.mcp.registry import binding_from_row, resolve_connection
from cloud_agent.schemas.mcp import McpBindingInput  # noqa: TC001 — FastAPI resolves it.
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

router = APIRouter(prefix="/v1", tags=["agent-mcp"], dependencies=[Depends(never_cached)])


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


class BindingsResponse(BaseModel):
    """Every connection a session may use."""

    bindings: list[BindingResponse] = Field(default_factory=list)


async def _require_thread(job_store: Storage, *, thread_id: str, user_id: str) -> None:
    """Refuse a thread this user does not own."""
    thread = await job_store.conversation_queries.get_thread(thread_id)
    if thread is None or str(thread.get("user_id")) != user_id:
        raise _not_found("no such conversation")
    log_context.add(thread_id=thread_id)


@router.get("/tasks/{task_id}/mcp-bindings", response_model=BindingsResponse)
async def get_thread_bindings(
    thread_id: ThreadOfTask,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> BindingsResponse:
    """What one session may use, and what each connection offers."""
    job_store = _require_store(store)
    await _require_thread(job_store, thread_id=thread_id, user_id=user["user_id"])
    return BindingsResponse(
        bindings=await _binding_views(job_store, thread_id=thread_id, user_id=user["user_id"])
    )


@router.put("/tasks/{task_id}/mcp-bindings/{connection_id}", response_model=BindingsResponse)
async def update_thread_binding(
    thread_id: ThreadOfTask,
    connection_id: int,
    body: McpBindingInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> BindingsResponse:
    """Change one server without overwriting another server's rules."""
    if body.connection_id != connection_id:
        raise _bad_request("the connection id does not match the requested server")
    job_store = _require_store(store)
    await _require_thread(job_store, thread_id=thread_id, user_id=user["user_id"])
    rows = await job_store.mcp.list_mcp_bindings(thread_id=thread_id)
    [prepared] = await prepare_bindings(
        job_store,
        [body],
        user_id=user["user_id"],
        require_usable=False,
        reserved=[
            (int(row["connection_id"]), str(row["alias"]))
            for row in rows
            if int(row["connection_id"]) != connection_id
        ],
        held={
            int(row["connection_id"]): binding_from_row({**row, "thread_id": thread_id})
            for row in rows
        },
    )
    await job_store.mcp.save_mcp_binding(thread_id=thread_id, binding=prepared)
    logger.info(
        "agent_mcp_bindings_replaced",
        extra={"event": "agent_mcp_bindings_replaced", "thread_id": thread_id},
    )
    return BindingsResponse(
        bindings=await _binding_views(job_store, thread_id=thread_id, user_id=user["user_id"])
    )


async def _binding_views(
    job_store: Storage, *, thread_id: str, user_id: str
) -> list[BindingResponse]:
    """Render every binding on one thread, with what each connection offers."""
    rows = await job_store.mcp.list_mcp_bindings(thread_id=thread_id)
    if not rows:
        return []
    connections = {
        int(row["id"]): row for row in await job_store.mcp.list_mcp_connections(user_id=user_id)
    }
    rows = [row for row in rows if int(row["connection_id"]) in connections]
    used = [int(row["connection_id"]) for row in rows]
    offers = await job_store.mcp.list_mcp_offers(
        connection_ids=[number for number in used if connections[number].get("enabled", True)]
    )
    views: list[BindingResponse] = []
    for row in rows:
        connection_id = int(row["connection_id"])
        resolved = await resolve_connection(
            job_store.mcp, row=connections[connection_id], load_snapshot=False
        )
        capabilities = [
            _capability_view(offer, CapabilityKind(offer["kind"]))
            for offer in offers.get(connection_id, ())
        ]
        views.append(
            BindingResponse(
                connection_id=connection_id,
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
            )
        )
    return views
