"""Runtime contracts, MCP configuration, and safe invocation helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar
from urllib.parse import urlsplit

from cloud_agent_shared.model_connections import ANTHROPIC_MESSAGES, RESPONSES
from cloud_agent_shared.protocol_compat import (
    ENV_CLIENT,
    ENV_MODEL,
    ENV_REASONING_EFFORT,
    ENV_UPSTREAM_KEY,
    ENV_UPSTREAM_RELAY,
    ENV_UPSTREAM_URL,
    ORIGIN_PLACEHOLDER,
    PASSTHROUGH,
    passthrough_authority,
    upstream_port,
)
from cloud_agent_shared.sandbox_mcp import SANDBOX_MCP_SERVER_NAME, SANDBOX_MCP_URL

from .events import RAW, NormalizedEvent, raw_payload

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


class ExactBaseUrl(str):
    """A model connection's Base URL, exactly as its owner wrote it: an OpenAI-style one."""

    __slots__ = ()
    #: Whether the CLI reaches it through its member's request meter (``meter_launch``),
    #: at the address ``metered_cli_url`` gives it.
    metered = False


class MeteredBaseUrl(ExactBaseUrl):
    """An OpenAI-style connection's URL, reached through the member's request meter."""

    __slots__ = ()
    metered = True


class MessagesBaseUrl(ExactBaseUrl):
    """An Anthropic Messages connection's URL, which only Claude Code takes."""

    __slots__ = ()


class MeteredMessagesBaseUrl(MessagesBaseUrl):
    """An Anthropic Messages connection's URL, reached through the member's request meter."""

    __slots__ = ()
    metered = True


class TranslatedBaseUrl(ExactBaseUrl):
    """A Chat Completions connection's URL, for a CLI that speaks another protocol.

    The CLI is pointed at its member's compatibility helper instead (``compat_launch``).
    """

    __slots__ = ()
    client_protocol = ""


class ResponsesViaChatUrl(TranslatedBaseUrl):
    """Codex's Responses, translated onto a Chat Completions connection."""

    __slots__ = ()
    client_protocol = RESPONSES


class MessagesViaChatUrl(TranslatedBaseUrl):
    """Claude Code's Anthropic Messages, translated onto a Chat Completions connection."""

    __slots__ = ()
    client_protocol = ANTHROPIC_MESSAGES


class SubscriptionBaseUrl(ExactBaseUrl):
    """The vendor of a turn on its owner's own sign-in, which the CLI reaches by itself.

    An adapter given one starts its CLI with no key and no Base URL, and without every
    variable that would outrank the stored login.
    """

    __slots__ = ()


class RuntimeConnectionUnsupportedError(RuntimeError):
    """Raised when a runtime is asked to run on a connection it cannot speak to."""


#: The image's interpreter running the helper the host installed (``compat_helper``).
COMPAT_LAUNCHER = ("/usr/bin/python3", "-I", "/usr/local/libexec/model-protocol-translator.pyz")


def first_party(runtime_id: str, base_url: str) -> bool:
    """Whether ``base_url`` is on the host ``runtime_id``'s CLI treats as its vendor's own.

    Claude Code decides features from that host name, so it must see it unmetered.
    """
    host = (urlsplit(base_url).hostname or "").lower()
    return runtime_id == "claude-code" and host == "api.anthropic.com"


def meters_direct_plan(runtime_id: str, base_url: str) -> bool:
    """Whether a direct plan's CLI runs behind its member's request meter."""
    return not first_party(runtime_id, base_url)


def connection_base_url(
    base_url: str,
    protocol: str,
    client_protocol: str = "",
    *,
    metered: bool = False,
    subscription: bool = False,
) -> ExactBaseUrl:
    """A connection's URL, typed by its plan so that only an adapter that speaks it takes it."""
    if subscription:
        return SubscriptionBaseUrl(base_url)
    if client_protocol and client_protocol != protocol:
        translated = {RESPONSES: ResponsesViaChatUrl, ANTHROPIC_MESSAGES: MessagesViaChatUrl}
        return translated[client_protocol](base_url)
    if protocol == ANTHROPIC_MESSAGES:
        return MeteredMessagesBaseUrl(base_url) if metered else MessagesBaseUrl(base_url)
    return MeteredBaseUrl(base_url) if metered else ExactBaseUrl(base_url)


def _upstream_authority(url: str) -> tuple[str, str]:
    """An upstream URL's scheme and the ``host[:port]`` both sides name it by."""
    parts = urlsplit(url)
    port = upstream_port(parts.scheme, parts.port)
    return parts.scheme, passthrough_authority(parts.hostname or "", port)


def _relay_upstream_env(url: str) -> dict[str, str]:
    """What tells the launcher its upstream is this host's model relay; empty otherwise.

    The relay is the one upstream reached over plain ``http``, and the launcher refuses
    ``http`` without this, and this on anything but ``http``.
    """
    return {ENV_UPSTREAM_RELAY: "1"} if urlsplit(url).scheme == "http" else {}


def metered_cli_url(url: str) -> str:
    """Where a metered CLI is told ``url`` is: its member's meter, then the authority and path.

    The launcher writes the meter's loopback origin over the placeholder.
    """
    _scheme, authority = _upstream_authority(url)
    return f"{ORIGIN_PLACEHOLDER}/{authority}{urlsplit(url).path}"


def meter_launch(
    argv: list[str], env: dict[str, str], url: str
) -> tuple[list[str], dict[str, str]]:
    """A direct plan's launch behind its member's request meter, which is told no key."""
    scheme, authority = _upstream_authority(url)
    return [*COMPAT_LAUNCHER, *argv], {
        **env,
        ENV_CLIENT: PASSTHROUGH,
        ENV_UPSTREAM_URL: f"{scheme}://{authority}",
        **_relay_upstream_env(url),
    }


def compat_launch(
    argv: list[str],
    env: dict[str, str],
    url: TranslatedBaseUrl,
    credential: str,
    *,
    model: str,
    reasoning_effort: str | None,
) -> tuple[list[str], dict[str, str]]:
    """The CLI's launch behind the member's compatibility helper.

    The launcher consumes the upstream's URL and key and removes them from the
    environment before it becomes the CLI (``cloud_agent_host.protocol_translator``).
    ``model`` is the one the helper is locked to.
    """
    return [*COMPAT_LAUNCHER, *argv], {
        **env,
        ENV_CLIENT: url.client_protocol,
        ENV_UPSTREAM_URL: str(url),
        ENV_UPSTREAM_KEY: credential,
        ENV_MODEL: model,
        **({ENV_REASONING_EFFORT: reasoning_effort} if reasoning_effort else {}),
        **_relay_upstream_env(url),
    }


def openai_base_url(base_url: ExactBaseUrl) -> str:
    """The base URL an OpenAI-style CLI appends its own path to.

    Refuses a connection of another protocol, so its key never reaches the wrong one.
    """
    if isinstance(base_url, MessagesBaseUrl):
        raise RuntimeConnectionUnsupportedError(
            "this agent speaks an OpenAI protocol, and the connection offers Anthropic Messages"
        )
    if isinstance(base_url, TranslatedBaseUrl):
        raise RuntimeConnectionUnsupportedError(
            "this agent is not run through the protocol compatibility helper"
        )
    return metered_cli_url(base_url) if base_url.metered else str(base_url)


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


@dataclass(frozen=True)
class RuntimeMCPConfig:
    """The MCP connections available to one agent run, and where they are."""

    #: Whether the run has MCP at all; the relay resolves each alias itself.
    server_ids: tuple[str, ...] = ()
    #: The MCP relay as the sandbox reaches it, never the inference address.
    base_url: str = ""
    #: The ``mcp``-scoped token, never the inference credential.
    credential: str = ""
    #: Whether the run also reaches the sandbox's MCP gateway, which checks the same
    #: credential (``cloud_agent_shared.sandbox_mcp``).
    sandbox: bool = False


EMPTY_RUNTIME_MCP_CONFIG = RuntimeMCPConfig()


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
