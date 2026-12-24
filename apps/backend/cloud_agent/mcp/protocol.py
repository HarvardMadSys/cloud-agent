"""The MCP surfaces the platform speaks, and how versions are negotiated.

A catalogue past a bound is refused rather than stored short, and each name is
presented namespaced and sanitized: a CLI constrains names more than MCP does.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from cloud_agent.mcp.jsonrpc import (
    MAX_MESSAGE_BYTES,
    MAX_MESSAGE_VALUES,
    JsonRpcError,
    MessageTooLarge,
)
from cloud_agent.mcp.models import (
    PREFERRED_PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    Capability,
    CapabilityKind,
    CapabilitySnapshot,
)
from cloud_agent_shared.json_values import count_values
from cloud_agent_shared.storable_text import (
    finite_json,
    is_storable_json,
    storable_json,
    storable_text,
)

INITIALIZE = "initialize"
INITIALIZED = "notifications/initialized"
PING = "ping"
TOOLS_LIST = "tools/list"
TOOLS_CALL = "tools/call"
RESOURCES_LIST = "resources/list"
RESOURCES_READ = "resources/read"
RESOURCES_TEMPLATES_LIST = "resources/templates/list"
PROMPTS_LIST = "prompts/list"
PROMPTS_GET = "prompts/get"
SERVER_DISCOVER = "server/discover"

#: Answered with no roots. Sampling and elicitation are refused.
ROOTS_LIST = "roots/list"

#: ``_meta`` keys the stateless era carries on every request.
META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

RESULT_TYPE_COMPLETE = "complete"
RESULT_TYPE_INPUT_REQUIRED = "input_required"

MAX_PAGES = 64
#: Entries one surface may list, and all four together. A catalogue is stored, and reloaded with
#: every message the relay routes to its server.
MAX_SURFACE_ITEMS = 2_000
MAX_CATALOGUE_ITEMS = 4_000
#: The most a kept catalogue may hold, as the compact JSON of the fields kept.
MAX_CATALOGUE_BYTES = MAX_MESSAGE_BYTES
MAX_CATALOGUE_VALUES = MAX_MESSAGE_VALUES
#: The most one discovery reads, dropped entries and the server's notifications included.
MAX_DISCOVERY_READ_BYTES = 4 * MAX_MESSAGE_BYTES

#: What every coding agent accepts in a tool name; anything else is replaced.
_NAME_SAFE = re.compile(r"[^A-Za-z0-9_-]")
# The longest native prefix (Claude and Codex), so a bridge need not truncate the digest.
MAX_PRESENTED_NAME = 64 - len("mcp__session__")
_HASH_NAMESPACE = "mcp_h"
_DIGEST_HEX = 32
NAMESPACE_SEPARATOR = "__"


def request_meta(version: str) -> dict[str, Any]:
    """The ``_meta`` object every stateless-era request must carry."""
    return {
        META_PROTOCOL_VERSION: version,
        META_CLIENT_INFO: {"name": "hybridinference-cloud-agent", "version": "1"},
        META_CLIENT_CAPABILITIES: client_capabilities(),
    }


#: SEP-2243 copies an annotated argument into ``Mcp-Param-<name>``. The server rejects the call when
#: the header is missing or disagrees with the body.
_PARAM_HEADER_PREFIX = "Mcp-Param-"
_BASE64_SENTINEL_PREFIX = "=?base64?"
_BASE64_SENTINEL_SUFFIX = "?="
_MAX_SAFE_INTEGER = (1 << 53) - 1
_HEADER_TYPES = frozenset({"string", "integer", "boolean"})
#: An HTTP field-name.
_HEADER_NAME = re.compile(r"[0-9A-Za-z!#$%&'*+.^_`|~-]+")


def _requires_base64(value: str) -> bool:
    """Whether a string must travel as the SEP-2243 base64 sentinel."""
    if not value:
        return False
    if value[0] in " \t" or value[-1] in " \t":
        return True
    if any(ord(char) < 0x20 or ord(char) > 0x7E for char in value):
        return True
    return value.startswith(_BASE64_SENTINEL_PREFIX) and value.endswith(_BASE64_SENTINEL_SUFFIX)


def _encode_header_value(value: str) -> str:
    if not _requires_base64(value):
        return value
    encoded = base64.b64encode(value.encode()).decode("ascii")
    return f"{_BASE64_SENTINEL_PREFIX}{encoded}{_BASE64_SENTINEL_SUFFIX}"


def _primitive_header(value: Any, expected_type: str) -> str | None:
    """Render one annotated argument, or ``None`` when it is not that primitive."""
    if expected_type == "boolean":
        if isinstance(value, bool):
            return "true" if value else "false"
        return None
    if expected_type == "integer":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if isinstance(value, float) and (not math.isfinite(value) or value != math.trunc(value)):
            return None
        number = int(value)
        if number < -_MAX_SAFE_INTEGER or number > _MAX_SAFE_INTEGER:
            return None
        return str(number)
    if expected_type == "string" and isinstance(value, str):
        return _encode_header_value(value)
    return None


def _argument_at(arguments: Mapping[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = arguments
    for part in path:
        if not isinstance(current, Mapping):
            return None
        current = current.get(part)
    return current


def annotated_param_headers(
    schema: Mapping[str, Any], arguments: Mapping[str, Any]
) -> dict[str, str]:
    """Mirror the body's ``x-mcp-header`` arguments into the headers the server compares."""
    headers: dict[str, str] = {}
    claimed: set[str] = set()

    def walk(properties: Any, prefix: tuple[str, ...]) -> None:
        if not isinstance(properties, Mapping):
            return
        for name, prop in properties.items():
            if not isinstance(name, str) or not isinstance(prop, Mapping):
                continue
            path = (*prefix, name)
            header = prop.get("x-mcp-header")
            prop_type = prop.get("type")
            if (
                isinstance(header, str)
                and prop_type in _HEADER_TYPES
                and _HEADER_NAME.fullmatch(header)
                and header.casefold() not in claimed
            ):
                claimed.add(header.casefold())
                encoded = _primitive_header(_argument_at(arguments, path), prop_type)
                if encoded is not None:
                    headers[f"{_PARAM_HEADER_PREFIX}{header}"] = encoded
            walk(prop.get("properties"), path)

    walk(schema.get("properties"), ())
    return headers


def request_headers(
    method: str,
    params: Mapping[str, Any] | None,
    *,
    input_schema: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """The metadata headers a stateless-era HTTP request must repeat from its body."""
    headers = {"mcp-method": method}
    if isinstance(params, Mapping):
        name = params.get("name") or params.get("uri")
        if isinstance(name, str) and name:
            headers["mcp-name"] = _encode_header_value(name)
        arguments = params.get("arguments")
        if (
            method == TOOLS_CALL
            and isinstance(input_schema, Mapping)
            and isinstance(arguments, Mapping)
        ):
            headers.update(annotated_param_headers(input_schema, arguments))
    return headers


def input_required(result: Any) -> bool:
    """Whether a server is asking for input before it can answer."""
    return isinstance(result, Mapping) and result.get("resultType") == RESULT_TYPE_INPUT_REQUIRED


#: Optional capabilities, and what each lets a server do.
OPTIONAL_CAPABILITY_HANDLERS: Mapping[str, str] = {
    "elicitation": "the server may ask your user a question mid-call",
    "sampling": "the server may ask this platform to run a model call",
    "roots": "the server may ask which workspace roots are exposed",
    "resources.subscribe": "the server may push resource updates",
    "tasks": "the server may run long-lived asynchronous work",
    "apps": "the server may render an interactive application",
}


class ProtocolError(RuntimeError):
    """Raised when a version cannot be agreed or a reply is malformed."""


class ProtocolTransport(Protocol):
    """One connection to a server, as the protocol layer needs it."""

    async def request(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        """Send a request and return its result, raising on a JSON-RPC error."""
        ...

    async def notify(self, method: str) -> None:
        """Send a notification, which expects no reply."""
        ...


def client_capabilities() -> dict[str, Any]:
    """What this platform declares it can do: only what a handler exists for."""
    return {
        "roots": {"listChanged": False},
    }


def negotiate_version(server_supported: Iterable[str]) -> str:
    """Choose the newest revision both sides implement, or refuse."""
    offered = {str(version) for version in server_supported if version}
    for candidate in SUPPORTED_PROTOCOL_VERSIONS:
        if candidate in offered:
            return candidate
    supported = ", ".join(SUPPORTED_PROTOCOL_VERSIONS)
    seen = ", ".join(sorted(offered)) or "nothing"
    raise ProtocolError(
        f"this server speaks {seen}, which this platform does not implement. "
        f"Supported: {supported}."
    )


@dataclass(frozen=True)
class Handshake:
    """What was agreed with a server, through ``initialize`` or ``server/discover``."""

    protocol_version: str
    server_name: str = ""
    server_version: str = ""
    capabilities: Mapping[str, Any] = field(default_factory=dict)


def _agreed(version: str, server_info: Any, capabilities: Any) -> Handshake:
    info = server_info if isinstance(server_info, Mapping) else {}
    return Handshake(
        protocol_version=version,
        server_name=storable_text(str(info.get("name") or "")),
        server_version=storable_text(str(info.get("version") or "")),
        capabilities=capabilities if isinstance(capabilities, Mapping) else {},
    )


async def initialize(transport: ProtocolTransport) -> Handshake:
    """Perform the handshake era's ``initialize`` and return what was agreed."""
    result = await transport.request(
        INITIALIZE,
        {
            "protocolVersion": PREFERRED_PROTOCOL_VERSION,
            "capabilities": client_capabilities(),
            "clientInfo": {"name": "hybridinference-cloud-agent", "version": "1"},
        },
    )
    if not isinstance(result, Mapping):
        raise ProtocolError("the server's initialize reply is not an object")
    agreed = str(result.get("protocolVersion") or "")
    if agreed not in SUPPORTED_PROTOCOL_VERSIONS:
        raise ProtocolError(
            f"the server chose protocol version {agreed!r}, which this platform does not implement"
        )
    if agreed == PREFERRED_PROTOCOL_VERSION:
        raise ProtocolError(f"the server agreed to {agreed}, which has no handshake to agree to")
    return _agreed(agreed, result.get("serverInfo"), result.get("capabilities"))


async def discover_server(transport: ProtocolTransport) -> Handshake:
    """Read a stateless-era server's versions and capabilities through ``server/discover``."""
    result = await transport.request(SERVER_DISCOVER, None)
    if not isinstance(result, Mapping):
        raise ProtocolError("the server's discovery result is not an object")
    supported = result.get("supportedVersions")
    versions = [str(item) for item in supported] if isinstance(supported, list) else []
    # A server that names no versions answered the revision we sent.
    agreed = negotiate_version(versions) if versions else PREFERRED_PROTOCOL_VERSION
    meta = result.get("_meta")
    server_info = meta.get(META_SERVER_INFO) if isinstance(meta, Mapping) else None
    return _agreed(agreed, server_info, result.get("capabilities"))


def support_states(capabilities: Mapping[str, Any]) -> dict[str, str]:
    """Say, per optional capability a server offers, whether we can honour it."""
    states: dict[str, str] = {}
    for name, description in OPTIONAL_CAPABILITY_HANDLERS.items():
        root, _, child = name.partition(".")
        declared = capabilities.get(root)
        offered = isinstance(declared, Mapping) and (not child or child in declared)
        if not offered:
            continue
        states[name] = "platform-bridge" if name == "roots" else "unsupported"
        states[f"{name}.detail"] = description
    return states


def _page_items(result: Any, key: str) -> tuple[list[Mapping[str, Any]], str | None]:
    if not isinstance(result, Mapping):
        raise ProtocolError(f"the server's {key} reply is not an object")
    items = result.get(key, [])
    if not isinstance(items, list):
        raise ProtocolError(f"the server's {key} reply does not contain a list")
    cursor = result.get("nextCursor")
    return [item for item in items if isinstance(item, Mapping)], (str(cursor) if cursor else None)


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _encoded_size(text: str) -> int:
    """The UTF-8 length of ``text``; half a surrogate pair counts as three bytes."""
    return len(text.encode(errors="surrogatepass"))


@dataclass
class _Budget:
    """What is left for one discovery to read and keep, across every surface."""

    items: int = MAX_CATALOGUE_ITEMS
    kept_bytes: int = MAX_CATALOGUE_BYTES
    kept_values: int = MAX_CATALOGUE_VALUES
    read_bytes: int = MAX_DISCOVERY_READ_BYTES

    def read(self, result: Any, method: str) -> None:
        """Charge one decoded page, and refuse to go on past the read bound."""
        self.read_bytes -= _encoded_size(_compact(result))
        if self.read_bytes < 0:
            raise ProtocolError(
                f"the server sent more than {MAX_DISCOVERY_READ_BYTES // (1024 * 1024)} MiB "
                f"in answer to {method}; refusing a catalogue this large"
            )

    def keep(self, capability: Capability) -> None:
        """Charge one kept entry, and refuse a catalogue past its bounds."""
        self.items -= 1
        if self.items < 0:
            raise ProtocolError(
                f"the server lists more than {MAX_CATALOGUE_ITEMS:,} tools, resources, "
                "resource templates and prompts in all; refusing a catalogue this large"
            )
        entry = _compact(
            [
                capability.name,
                capability.description,
                capability.input_schema,
                capability.annotations,
            ]
        )
        self.kept_bytes -= _encoded_size(entry)
        if self.kept_bytes < 0:
            raise ProtocolError(
                f"the server's catalogue is larger than {MAX_CATALOGUE_BYTES // (1024 * 1024)} "
                "MiB; refusing a catalogue this large"
            )
        self.kept_values -= count_values(entry)
        if self.kept_values < 0:
            raise ProtocolError(
                f"the server's catalogue holds more than {MAX_CATALOGUE_VALUES:,} JSON values; "
                "refusing a catalogue this large"
            )


async def _collect(
    transport: ProtocolTransport,
    method: str,
    key: str,
    build: Callable[[Mapping[str, Any]], Capability | None],
    budget: _Budget,
) -> tuple[Capability, ...]:
    """Walk a paginated list method to its end, bounded by pages, a repeated cursor and ``budget``."""
    kept: list[Capability] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    for _ in range(MAX_PAGES):
        result = await transport.request(method, {"cursor": cursor} if cursor else None)
        budget.read(result, method)
        items, cursor = _page_items(result, key)
        for item in items:
            capability = build(item)
            if capability is None:
                continue
            capability = _storable(capability)
            if len(kept) == MAX_SURFACE_ITEMS:
                raise ProtocolError(
                    f"the server lists more than {MAX_SURFACE_ITEMS:,} entries on {method}; "
                    "refusing a catalogue this large"
                )
            budget.keep(capability)
            kept.append(capability)
        if not cursor:
            return tuple(kept)
        if cursor in seen_cursors:
            raise ProtocolError(
                f"the server repeated the pagination cursor on {method}; refusing to loop"
            )
        seen_cursors.add(cursor)
    raise ProtocolError(f"the server paginated {method} beyond {MAX_PAGES} pages")


def _storable(capability: Capability) -> Capability:
    """``capability`` with what Postgres cannot store replaced in all but its name."""
    return replace(
        capability,
        description=storable_text(capability.description),
        input_schema=finite_json(storable_json(capability.input_schema)),
        annotations=finite_json(storable_json(capability.annotations)),
    )


def _named(item: Mapping[str, Any], key: str) -> str | None:
    """The entry's name, or ``None`` for one that cannot be kept: repaired, it would name another."""
    name = item.get(key)
    return name if isinstance(name, str) and name and is_storable_json(name) else None


def _tool(item: Mapping[str, Any]) -> Capability | None:
    name = _named(item, "name")
    if name is None:
        return None
    schema = item.get("inputSchema")
    annotations = item.get("annotations")
    return Capability(
        kind=CapabilityKind.TOOL,
        name=name,
        description=str(item.get("description") or ""),
        input_schema=schema if isinstance(schema, Mapping) else None,
        annotations=annotations if isinstance(annotations, Mapping) else {},
    )


def _resource(item: Mapping[str, Any]) -> Capability | None:
    name = _named(item, "uri")
    if name is None:
        return None
    return Capability(
        kind=CapabilityKind.RESOURCE,
        name=name,
        description=str(item.get("name") or item.get("description") or ""),
        input_schema={"mimeType": item.get("mimeType"), "size": item.get("size")},
    )


def _resource_template(item: Mapping[str, Any]) -> Capability | None:
    name = _named(item, "uriTemplate")
    if name is None:
        return None
    return Capability(
        kind=CapabilityKind.RESOURCE_TEMPLATE,
        name=name,
        description=str(item.get("name") or item.get("description") or ""),
        input_schema={"mimeType": item.get("mimeType")},
    )


def _prompt(item: Mapping[str, Any]) -> Capability | None:
    name = _named(item, "name")
    if name is None:
        return None
    arguments = item.get("arguments")
    return Capability(
        kind=CapabilityKind.PROMPT,
        name=name,
        description=str(item.get("description") or ""),
        input_schema={"arguments": arguments} if isinstance(arguments, list) else None,
    )


async def discover(
    transport: ProtocolTransport,
    handshake: Handshake,
    *,
    connection_id: str,
    config_revision: int,
    capability_revision: int,
) -> CapabilitySnapshot:
    """Read every surface the server declared, and record what it offered."""
    capabilities = handshake.capabilities
    budget = _Budget()
    tools: tuple[Capability, ...] = ()
    if isinstance(capabilities.get("tools"), Mapping):
        tools = await _collect(transport, TOOLS_LIST, "tools", _tool, budget)

    resources: tuple[Capability, ...] = ()
    templates: tuple[Capability, ...] = ()
    if isinstance(capabilities.get("resources"), Mapping):
        resources = await _collect(transport, RESOURCES_LIST, "resources", _resource, budget)
        try:
            templates = await _collect(
                transport,
                RESOURCES_TEMPLATES_LIST,
                "resourceTemplates",
                _resource_template,
                budget,
            )
        except MessageTooLarge:
            raise
        except JsonRpcError:
            # Templates are optional even when resources are supported.
            templates = ()

    prompts: tuple[Capability, ...] = ()
    if isinstance(capabilities.get("prompts"), Mapping):
        prompts = await _collect(transport, PROMPTS_LIST, "prompts", _prompt, budget)

    return CapabilitySnapshot(
        connection_id=connection_id,
        capability_revision=capability_revision,
        config_revision=config_revision,
        protocol_version=handshake.protocol_version,
        server_name=handshake.server_name,
        server_version=handshake.server_version,
        tools=tools,
        resources=resources,
        resource_templates=templates,
        prompts=prompts,
        support=support_states(capabilities),
    )


def sanitize_name(raw: str) -> str:
    """Make one component safe for a CLI's tool-name grammar."""
    cleaned = _NAME_SAFE.sub("_", (raw or "").strip())
    cleaned = cleaned.strip("_")
    return cleaned or "tool"


def presented_name(alias: str, capability: str) -> str:
    """Build a stable CLI name from the complete alias and upstream name.

    Any lossy normalization, truncation or ambiguous alias gets a digest of the
    original pair. A suffix based on catalogue order would let a cached name reach
    a different tool after a sibling disappears.
    """
    candidate = f"{sanitize_name(alias)}{NAMESPACE_SEPARATOR}{sanitize_name(capability)}"
    if (
        candidate == f"{alias}{NAMESPACE_SEPARATOR}{capability}"
        and NAMESPACE_SEPARATOR not in alias
        and alias != _HASH_NAMESPACE
        and len(candidate) <= MAX_PRESENTED_NAME
    ):
        return candidate
    digest = hashlib.sha256(json.dumps([alias, capability]).encode()).hexdigest()[:_DIGEST_HEX]
    # pi strips a leading underscore, so the namespace is a word.
    prefix = f"{_HASH_NAMESPACE}{NAMESPACE_SEPARATOR}"
    budget = MAX_PRESENTED_NAME - len(prefix) - len(digest) - len(NAMESPACE_SEPARATOR)
    return f"{prefix}{candidate[:budget]}{NAMESPACE_SEPARATOR}{digest}"


def may_present(alias: str, presented: str) -> bool:
    """Whether :func:`presented_name` could give ``presented`` for some capability of ``alias``.

    Never false for the alias that does present it; a wrong true only costs one
    binding the catalogue then rules out.
    """
    if presented.startswith(f"{alias}{NAMESPACE_SEPARATOR}"):
        return True
    prefix = f"{_HASH_NAMESPACE}{NAMESPACE_SEPARATOR}"
    tail = len(NAMESPACE_SEPARATOR) + _DIGEST_HEX
    if not presented.startswith(prefix) or len(presented) < len(prefix) + tail:
        return False
    head = presented[len(prefix) : len(presented) - tail]
    expected = f"{sanitize_name(alias)}{NAMESPACE_SEPARATOR}"
    return head.startswith(expected) or expected.startswith(head)


def presenting(identity: Mapping[str, Any], presented: str) -> dict[str, Any]:
    """``identity`` with only the bindings that could present one name, so no other is decrypted."""
    rows = identity.get("mcp_bindings") or []
    narrowed = [row for row in rows if may_present(str(row.get("alias") or ""), presented)]
    return {**identity, "mcp_bindings": narrowed}
