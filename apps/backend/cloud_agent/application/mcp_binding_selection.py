"""One check for what a session may use of its owner's MCP connections.

A new session's admission and a change to a running session's selection pass the
same rules, so the same request gets the same answer and the same aliases on
either path:

- a binding is on only when some rule allows (or confirms) a capability, or
  ``use_defaults`` asks for every tool the server lists;
- a rule naming a tool the server's last discovery did not list is refused, also
  before any discovery, since it could grant something unexpected after the next.
  One the session already holds, sent back unchanged as its switch does, is taken:
  the server dropped the tool since. A rule that allowed it goes, so that a later
  tool of the same name is not allowed by it; a ``deny`` stays;
- a connection that cannot be used is refused when ``require_usable`` is set, and
  stored otherwise, for the session to show as unavailable.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.errors import Refused
from cloud_agent.mcp.authorization import binding_from_selection, binding_row
from cloud_agent.mcp.binding_aliases import binding_aliases, default_alias
from cloud_agent.mcp.models import ToolPolicy
from cloud_agent.mcp.registry import resolve_connection, snapshot_from_row

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.mcp.models import CapabilitySnapshot
    from cloud_agent.mcp.registry import ResolvedConnection
    from cloud_agent.ports import McpConnectionRepository
    from cloud_agent.schemas.mcp import McpBindingInput


def _invalid(message: str) -> Refused:
    return Refused("invalid", "invalid_mcp_selection", message)


def _policies(selected: Mapping[str, str]) -> dict[str, ToolPolicy]:
    """Read one capability kind's rules."""
    rules: dict[str, ToolPolicy] = {}
    for name, value in selected.items():
        try:
            rules[str(name)] = ToolPolicy(str(value))
        except ValueError as exc:
            allowed = ", ".join(item.value for item in ToolPolicy)
            raise _invalid(f"unknown MCP policy {value!r}; use one of: {allowed}.") from exc
    return rules


async def _snapshot(
    store: McpConnectionRepository, resolved: ResolvedConnection, *, connection_id: int
) -> CapabilitySnapshot | None:
    """The connection's last discovery, also when it is turned off and resolving skipped it."""
    if resolved.snapshot is not None or resolved.usable:
        return resolved.snapshot
    row = await store.get_mcp_capabilities(connection_id=connection_id)
    return snapshot_from_row(row) if row is not None else None


def _tool_rules(
    entry: McpBindingInput,
    snapshot: CapabilitySnapshot | None,
    held: Mapping[str, str],
    *,
    label: str,
) -> dict[str, ToolPolicy]:
    """The tool rules to store, given what the server last listed and what the session ``held``."""
    rules = _policies(entry.tools)
    offered = {capability.name for capability in (snapshot.tools if snapshot else ())}
    missing = sorted(set(rules) - offered)
    unknown = [name for name in missing if held.get(name) != rules[name].value]
    if unknown:
        raise _invalid(
            f"{label!r} does not offer: {', '.join(unknown)}. "
            "Run a connection test to refresh what it advertises."
        )
    if snapshot is None:
        # Not listed since its address changed: that says nothing about any tool.
        return rules
    return {
        name: policy
        for name, policy in rules.items()
        if name in offered or policy is ToolPolicy.DENY
    }


async def _prepare_one(
    store: McpConnectionRepository,
    entry: McpBindingInput,
    row: Mapping[str, Any],
    *,
    require_usable: bool,
    held: Mapping[str, str],
) -> dict[str, Any]:
    """One requested binding as the store saves it, before its alias is assigned."""
    resolved = await resolve_connection(store, row=row)
    if require_usable and not resolved.usable:
        raise _invalid(
            f"the {resolved.connection.label!r} MCP connection cannot be used: {resolved.error}"
        )
    snapshot = await _snapshot(store, resolved, connection_id=entry.connection_id)
    rules = _tool_rules(entry, snapshot, held, label=resolved.connection.label)
    resources = _policies(entry.resources)
    prompts = _policies(entry.prompts)
    selected = any(
        policy is not ToolPolicy.DENY
        for policies in (rules, resources, prompts)
        for policy in policies.values()
    )
    if entry.enabled and not (selected or entry.use_defaults) and len(rules) < len(entry.tools):
        raise _invalid(
            f"{resolved.connection.label!r} no longer offers any tool this conversation allowed. "
            "Choose its tools again and save the permissions."
        )
    binding = binding_from_selection(
        thread_id="",
        connection=resolved.connection,
        alias="",
        rules=rules,
        resources=resources,
        prompts=prompts,
    )
    return binding_row(
        replace(
            binding,
            enabled=entry.enabled and (selected or entry.use_defaults),
            selection_pending=entry.use_defaults,
        )
    )


async def prepare_bindings(
    store: McpConnectionRepository,
    requested: Sequence[McpBindingInput],
    *,
    user_id: str,
    require_usable: bool,
    reserved: Sequence[tuple[int, str]] = (),
    held: Mapping[int, Mapping[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Check a session's requested bindings and return them as the store saves them.

    ``reserved`` holds the ``(connection_id, alias)`` of bindings the session keeps
    unchanged, whose aliases a requested one may not take. ``held`` holds the tool rules it has
    now, by connection. Nothing is written here.
    """
    prepared: list[dict[str, Any]] = []
    aliases: list[tuple[int, str | None, str]] = []
    for entry in requested:
        row = await store.get_mcp_connection(connection_id=entry.connection_id, user_id=user_id)
        if row is None:
            raise _invalid(f"you have no MCP connection with id {entry.connection_id}.")
        prepared.append(
            await _prepare_one(
                store,
                entry,
                row,
                require_usable=require_usable,
                held=(held or {}).get(entry.connection_id, {}),
            )
        )
        aliases.append((entry.connection_id, entry.alias, default_alias(row)))
    kept = [(connection_id, alias, alias) for connection_id, alias in reserved]
    try:
        assigned = binding_aliases([*kept, *aliases])[len(kept) :]
    except ValueError as exc:
        raise _invalid(str(exc)) from exc
    for stored, alias in zip(prepared, assigned, strict=True):
        stored["alias"] = alias
    return prepared
