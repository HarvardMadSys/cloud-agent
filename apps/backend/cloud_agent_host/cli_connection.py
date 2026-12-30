"""What an agent CLI is connected to: its model, and the MCP servers of its run.

A model's Base URL has a type for the way the CLI reaches it: by itself, through its member's
request meter, or through the member's compatibility helper. The helper and the meter are one
program, which the host installs into the sandbox (``member_setup.compat_helper``) and which starts
the CLI.
"""

from __future__ import annotations

from dataclasses import dataclass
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
    environment before it becomes the CLI (``cloud_agent_host.loopback.protocol_translator``).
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
