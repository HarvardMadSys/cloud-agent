"""One check for what a session may use of its owner's MCP connections.

A new session's admission and a change to a running session's selection pass the
same rules, so the same request gets the same answer and the same aliases on
either path:

- a binding is on only when some rule allows (or confirms) a capability, or
  ``use_defaults`` asks for every tool the server lists;
- a rule naming a tool the server's last discovery did not list is refused, also
  before any discovery, since it could grant something unexpected after the next.
  One the session already holds, sent back unchanged as its switch does, is taken:
  the server dropped the tool since. A rule that allowed it becomes a ``deny``, so that
  a later tool of the same name is not allowed by it, unless the session allows
  everything it has no rule for;
- turning a binding off and on changes no permission: no denial is lost, everything is
  allowed only where it was or where nothing was chosen, and one that would allow nothing
  is refused;
- the calls of a program in the sandbox pass no rules, so its switch needs no allowed tool;
- a connection that cannot be used is refused when ``require_usable`` is set, and
  stored otherwise, for the session to show as unavailable.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.errors import Refused
from cloud_agent.mcp.authorization import binding_from_selection, binding_row
from cloud_agent.mcp.binding_aliases import binding_aliases, default_alias
from cloud_agent.mcp.models import ExecutionLocation, ToolPolicy
from cloud_agent.mcp.registry import resolve_connection, snapshot_from_row

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.mcp.models import CapabilitySnapshot, ThreadBinding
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
    held: ThreadBinding | None,
    *,
    label: str,
) -> dict[str, ToolPolicy]:
    """The tool rules to store, given what the server last listed and what the session ``held``."""
    rules = _policies(entry.tools)
    offered = {capability.name for capability in (snapshot.tools if snapshot else ())}
    missing = sorted(set(rules) - offered)
    kept = {name: rule.policy for name, rule in held.rules.items()} if held else {}
    unknown = [name for name in missing if kept.get(name) is not rules[name]]
    if unknown:
        raise _invalid(
            f"{label!r} does not offer: {', '.join(unknown)}. "
            "Run a connection test to refresh what it advertises."
        )
    if snapshot is None:
        # Not listed since its address changed: that says nothing about any tool.
        return rules
    for name in missing:
        if held is not None and held.selection_pending and rules[name] is not ToolPolicy.DENY:
            # Every tool without a rule is allowed here, the returning one as any other.
            del rules[name]
        else:
            rules[name] = ToolPolicy.DENY
    return rules


@dataclass(frozen=True)
class _Selection:
    """What a session's binding is about to hold."""

    rules: dict[str, ToolPolicy]
    resources: dict[str, ToolPolicy]
    prompts: dict[str, ToolPolicy]
    #: Every capability without a rule is allowed.
    defaults: bool

    @property
    def usable(self) -> bool:
        """Whether anything of the server may be used."""
        return self.defaults or any(
            policy is not ToolPolicy.DENY
            for policies in (self.rules, self.resources, self.prompts)
            for policy in policies.values()
        )


def _switched(asked: _Selection, held: ThreadBinding) -> _Selection:
    """``asked`` as a change of the switch may store it.

    Turning a server off or on is no change of its permissions: every denial of the session
    stays unless the request names the capability, and only a session that allowed everything,
    or has chosen nothing yet, allows everything afterwards.
    """

    def denied(policies: Mapping[str, ToolPolicy]) -> dict[str, ToolPolicy]:
        return {name: policy for name, policy in policies.items() if policy is ToolPolicy.DENY}

    chosen = bool(held.rules or held.resource_rules or held.prompt_rules)
    tools = {name: rule.policy for name, rule in held.rules.items()}
    return _Selection(
        rules=denied(tools) | asked.rules,
        resources=denied(held.resource_rules) | asked.resources,
        prompts=denied(held.prompt_rules) | asked.prompts,
        defaults=asked.defaults and (held.selection_pending or not chosen),
    )


def _nothing_allowed(resolved: ResolvedConnection) -> Refused:
    """Why a server is not switched on, and what the owner can do about it."""
    label = resolved.connection.label
    if resolved.snapshot is None or not resolved.snapshot.all_capabilities():
        return _invalid(
            f"{label!r} stays off: this task allows none of its tools, and they cannot be shown "
            "at the moment. Turn on and test the connection in Settings. Then allow a tool under "
            "Tool permissions in this task, and switch the server on again."
        )
    return _invalid(
        f"{label!r} stays off: this task allows none of the tools it offers now. Under Tool "
        "permissions in this task, open its Tools and permissions, allow a tool and save, or "
        "reset to allow every tool. Then switch it on again."
    )


async def _prepare_one(
    store: McpConnectionRepository,
    entry: McpBindingInput,
    row: Mapping[str, Any],
    *,
    require_usable: bool,
    held: ThreadBinding | None,
) -> dict[str, Any]:
    """One requested binding as the store saves it, before its alias is assigned."""
    resolved = await resolve_connection(store, row=row)
    connection = resolved.connection
    if require_usable and not resolved.usable:
        raise _invalid(f"the {connection.label!r} MCP connection cannot be used: {resolved.error}")
    snapshot = await _snapshot(store, resolved, connection_id=entry.connection_id)
    selection = _Selection(
        rules=_tool_rules(entry, snapshot, held, label=connection.label),
        resources=_policies(entry.resources),
        prompts=_policies(entry.prompts),
        defaults=entry.use_defaults,
    )
    switched = held is not None and held.enabled is not entry.enabled
    if held is not None and switched:
        selection = _switched(selection, held)
    asked = _policies(entry.tools)
    # A program runs beside the agent, and none of its calls passes a rule: its tools were all
    # allowed whenever it was on. So a request that changes none of its rules needs no allowed one.
    usable = selection.usable or (
        held is not None
        and connection.config.location is ExecutionLocation.SANDBOX
        and (switched or asked == {name: rule.policy for name, rule in held.rules.items()})
    )
    dropped = any(selection.rules.get(name) is not policy for name, policy in asked.items())
    if entry.enabled and not usable and (switched or dropped):
        raise _nothing_allowed(resolved)
    binding = binding_from_selection(
        thread_id="",
        connection=connection,
        alias="",
        rules=selection.rules,
        resources=selection.resources,
        prompts=selection.prompts,
    )
    return binding_row(
        replace(
            binding,
            enabled=entry.enabled and usable,
            selection_pending=selection.defaults,
        )
    )


async def prepare_bindings(
    store: McpConnectionRepository,
    requested: Sequence[McpBindingInput],
    *,
    user_id: str,
    require_usable: bool,
    reserved: Sequence[tuple[int, str]] = (),
    held: Mapping[int, ThreadBinding] | None = None,
) -> list[dict[str, Any]]:
    """Check a session's requested bindings and return them as the store saves them.

    ``reserved`` holds the ``(connection_id, alias)`` of bindings the session keeps
    unchanged, whose aliases a requested one may not take. ``held`` holds the bindings it has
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
                held=(held or {}).get(entry.connection_id),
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
