"""The base of every CLI's adapter, and what the adapters share for MCP."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar
from urllib.parse import urlsplit

from cloud_agent_host.cli_connection import ExactBaseUrl, RuntimeMCPConfig, openai_base_url
from cloud_agent_host.cli_events.normalized_event import RAW, NormalizedEvent, raw_payload
from cloud_agent_shared.sandbox_mcp import SANDBOX_MCP_SERVER_NAME, SANDBOX_MCP_URL

if TYPE_CHECKING:
    from cloud_agent_host.shortened_record import ShortenedRecord
    from cloud_agent_shared.runtime_catalog import RuntimeDefinition

#: The environment variable that carries the MCP relay's token. Every generated MCP
#: config references this name, so the token is never a process argument.
MCP_TOKEN_ENV = "AGENT_MCP_TOKEN"

#: The MCP endpoints, a JSON ``{name: url}``, for an image-shipped wrapper to merge into
#: the config it writes in its CLI's own dialect.
MCP_SERVERS_ENV = "AGENT_MCP_SERVERS"

#: The one MCP entry every CLI is given: the relay's merged host, whose tool names carry
#: each connection's alias. Fixed, because some CLIs gate entries by name and exact URL.
MERGED_MCP_SERVER_NAME = "session"


def merged_mcp_server(tool_name: object, *, separator: str) -> dict[str, str]:
    """``{"mcp_server": ...}`` for a call named under the merged entry, else ``{}``.

    pi's bridge, OpenCode and Kilo prefix the entry's name onto the relay's
    ``<alias>__<tool>``. A relay tool may be called "task" or "list_agents", and the
    server is what says it is not the runtime's own delegation.
    """
    prefix = f"{MERGED_MCP_SERVER_NAME}{separator}"
    if isinstance(tool_name, str) and tool_name.startswith(prefix) and tool_name != prefix:
        return {"mcp_server": MERGED_MCP_SERVER_NAME}
    return {}


class RuntimeMCPUnavailableError(RuntimeError):
    """Raised when MCP is requested before a runtime has a mediated path."""


class RuntimeEffortUnsupportedError(RuntimeError):
    """Raised when an effort is requested of a runtime that cannot express it."""


class AgentRuntime:
    """Base adapter for one Agent CLI, whose ``prepare_live`` builds its resident process."""

    name: str
    binary: str
    #: The CLI's entry in the shared catalog: its MCP support and reasoning efforts.
    definition: ClassVar[RuntimeDefinition]
    #: The host the CLI treats as its vendor's own, for a CLI that decides features from the
    #: name of the host it calls. It must see that one unmetered.
    vendor_host: ClassVar[str] = ""

    @classmethod
    def first_party(cls, base_url: str) -> bool:
        """Whether ``base_url`` is on the CLI's ``vendor_host``."""
        host = (urlsplit(base_url).hostname or "").lower()
        return bool(host) and host == cls.vendor_host.lower()

    def _check_effort(self, effort: str | None) -> str | None:
        """Return ``effort`` (``None`` is Auto), refusing a level this runtime never declared."""
        declared = self.definition.reasoning_efforts
        if effort is not None and effort not in declared:
            raise RuntimeEffortUnsupportedError(
                f"runtime {self.name!r} cannot express reasoning effort {effort!r} "
                f"(declares {list(declared)})"
            )
        return effort

    @staticmethod
    def relay_urls(config: RuntimeMCPConfig) -> dict[str, str]:
        """The MCP endpoints of one run by server name; empty when it asked for no servers."""
        if not config.server_ids:
            return {}
        if not config.base_url:
            raise RuntimeMCPUnavailableError(
                "MCP was requested but no relay address was configured for this run"
            )
        if not config.credential:
            raise RuntimeMCPUnavailableError(
                "MCP was requested but no relay credential was minted for this run"
            )
        base = config.base_url.rstrip("/").removesuffix("/v1")
        endpoints = {MERGED_MCP_SERVER_NAME: f"{base}/v1/agent/mcp"}
        if config.sandbox:
            endpoints[SANDBOX_MCP_SERVER_NAME] = SANDBOX_MCP_URL
        return endpoints

    def shorten_line(self, start: str) -> str | ShortenedRecord | None:
        """What to read for a line past the byte limit that begins with ``start``.

        ``None`` refuses the line, which ends the process. A whole line stands in for one that
        repeats what earlier lines said. A runtime whose parser and session know a record by its
        ``SHORTENED`` mark returns a :class:`ShortenedRecord`.
        """
        del start
        return None

    def parse_event(self, line: str) -> NormalizedEvent | None:
        """Map one output line onto a normalized event, or ``None`` to skip."""
        raise NotImplementedError

    def overdue_previews(self) -> list[dict[str, Any]]:
        """The :meth:`ReplyPreview.overdue` pieces of an adapter that previews the answer itself."""
        return []

    def start_turn(self) -> None:
        """Forget what an earlier turn left unfinished, whose last lines may never have come."""

    def _wrapper_env(
        self, model_base_url: ExactBaseUrl, credential: str, mcp_config: RuntimeMCPConfig
    ) -> dict[str, str]:
        """What an image-shipped wrapper configures its CLI from.

        The MCP variables are set even without servers: the wrapper shuts out every other
        MCP source either way, and no reference is left dangling.
        """
        return {
            "OPENAI_BASE_URL": openai_base_url(model_base_url),
            "OPENAI_API_KEY": credential,
            "MCP_TOOL_TIMEOUT": "1560000",
            MCP_SERVERS_ENV: json.dumps(self.relay_urls(mcp_config), sort_keys=True),
            MCP_TOKEN_ENV: mcp_config.credential,
        }

    @staticmethod
    def _raw(line: str, reason: str) -> NormalizedEvent:
        """Wrap an unrecognized line so nothing is silently lost."""
        return NormalizedEvent(RAW, raw_payload(line, reason=reason))
