"""Grok Build's resident process: its Agent Client Protocol (ACP) mode over stdio.

ACP is JSON-RPC 2.0, one message per line. The client (this host) starts a
session with ``session/new`` or picks one up with ``session/load``, sends each
turn as ``session/prompt``, and reads the agent's progress from
``session/update`` notifications until the prompt's own response says why the
turn stopped. :mod:`cloud_agent_host.runtimes.acp.session` speaks it; this
module builds the process and maps one update onto the platform's events.

Grok Build runs only on its owner's own Grok sign-in (``SubscriptionBaseUrl``):
it is given no key, no Base URL and no MCP relay. Verified against 1.0.92 with
an empty home: ``initialize`` answers without a sign-in, and ``session/new``
then answers ``Authentication required`` (JSON-RPC error ``-32000``).
"""

from __future__ import annotations

from typing import Any

from cloud_agent_shared.runtime_catalog import GROK
from cloud_agent_shared.subscriptions import GROK_SUBSCRIPTION

from ..base import (
    EMPTY_RUNTIME_MCP_CONFIG,
    AgentRuntime,
    RuntimeCapabilities,
    RuntimeConnectionUnsupportedError,
    RuntimeMCPConfig,
    SubscriptionBaseUrl,
)
from ..events import (
    MESSAGE,
    THINKING,
    TOOL_RESULT,
    TOOL_USE,
    NormalizedEvent,
    _truncate,
)

#: The JSON-RPC error ACP answers a session request with when nobody is signed in.
AUTH_REQUIRED_CODE = -32000

#: Tool call states after which a call has its result.
_FINISHED_TOOL_STATES = frozenset({"completed", "failed"})


def _content_text(content: Any) -> str:
    """The text of an ACP content block, or of a list of them; nothing else is text."""
    if isinstance(content, list):
        return "".join(_content_text(item) for item in content)
    if not isinstance(content, dict):
        return ""
    if content.get("type") == "text":
        return str(content.get("text") or "")
    # A tool call's content wraps its block: {"type": "content", "content": {...}}.
    if content.get("type") == "content":
        return _content_text(content.get("content"))
    if content.get("type") == "diff":
        return f"{content.get('path') or ''} changed"
    return ""


class GrokRuntime(AgentRuntime):
    """Grok Build (``grok agent stdio``), one resident ACP process per member.

    ``--no-leader`` keeps the member's process its own: Grok can otherwise
    hand sessions to a shared leader process, which a sibling member would
    share. ``--always-approve`` runs its tools without asking, as every other
    agent here runs in its sandbox; a permission request that still arrives
    is answered by the session. It is not given ``--trust``, so a repository's
    own ``.grok`` configuration (its MCP servers and plugins) is not loaded at
    startup. The platform's instructions reach it as a home rule
    (``$GROK_HOME/rules``), which Grok loads in every project.
    """

    name = GROK.name
    binary = "grok"

    def __init__(self) -> None:
        """Remember this member's native ACP session id."""
        self.session_id: str | None = None

    def prepare_live(
        self,
        *,
        workdir: str,
        model: str,
        model_base_url: str,
        credential: str,
        provides_isolation: bool = False,
        mcp_config: RuntimeMCPConfig = EMPTY_RUNTIME_MCP_CONFIG,
        reasoning_effort: str | None = None,
        session_state_dir: str | None = None,
        resume_session_id: str | None = None,
        activation_dir: str | None = None,
        config_dir: str | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Build ``grok agent stdio`` for the member whose home is ``config_dir``.

        The session, not the argv, names a resumed session (``session/load``).
        """
        del workdir, credential, provides_isolation, session_state_dir, activation_dir
        del resume_session_id
        if not isinstance(model_base_url, SubscriptionBaseUrl):
            raise RuntimeConnectionUnsupportedError(
                "Grok Build runs only on its owner's own Grok sign-in"
            )
        if not config_dir:
            raise RuntimeConnectionUnsupportedError(
                "Grok Build needs its member's own home to keep its sessions in"
            )
        self._require_empty_mcp_config(mcp_config)
        self._check_effort(reasoning_effort)
        argv = [
            self.binary,
            "agent",
            "--no-leader",
            "--always-approve",
            "--model",
            model,
            "stdio",
        ]
        # Nothing that would outrank the owner's sign-in: the launch's sign-in
        # check removes every name in GROK_SUBSCRIPTION.clear_env from the
        # whole environment, the owner's own variables included.
        env = {
            "GROK_HOME": config_dir,
            # No API key, whatever the config says; no self-update.
            **dict(GROK_SUBSCRIPTION.cli_env),
            # Nobody is at the sandbox to answer a question mid-turn: the
            # agent decides, and the owner steers with the next message.
            "GROK_ASK_USER_QUESTION": "0",
        }
        return argv, env

    def parse_event(self, line: str) -> NormalizedEvent | None:
        """Lines are mapped by the session, which holds the turn's state."""
        del line
        return None

    def capabilities(self) -> RuntimeCapabilities:
        """No MCP relay and no reasoning control yet."""
        return RuntimeCapabilities(mcp=GROK.mcp, reasoning_efforts=GROK.reasoning_efforts)

    @staticmethod
    def tool_use(update: dict[str, Any]) -> NormalizedEvent:
        """A ``tool_call`` update as the tool use the UI renders."""
        title = str(update.get("title") or update.get("kind") or "tool")
        raw_input = update.get("rawInput")
        return NormalizedEvent(
            TOOL_USE,
            {
                "name": title[:200],
                "id": update.get("toolCallId"),
                # Keyed `input` like every other adapter: the UI renders it.
                "input": raw_input if raw_input is not None else {"title": title},
                **({"kind": update.get("kind")} if update.get("kind") else {}),
            },
        )

    @staticmethod
    def tool_result(update: dict[str, Any], name: str) -> NormalizedEvent:
        """A finished ``tool_call`` or ``tool_call_update`` as its result."""
        content = _content_text(update.get("content"))
        if not content and update.get("rawOutput") is not None:
            content = str(update.get("rawOutput"))
        return NormalizedEvent(
            TOOL_RESULT,
            {
                "tool_use_id": update.get("toolCallId"),
                "name": name[:200],
                "is_error": update.get("status") == "failed",
                "content": _truncate(content),
            },
        )

    @staticmethod
    def finished(update: dict[str, Any]) -> bool:
        """Whether a tool call update carries the call's final state."""
        return update.get("status") in _FINISHED_TOOL_STATES

    @staticmethod
    def text_event(kind: str, text: str, preview_id: str | None = None) -> NormalizedEvent:
        """One whole answer (``message``) or reasoning (``thinking``) block."""
        if kind == MESSAGE:
            return NormalizedEvent(
                MESSAGE, {"text": text, **({"preview_id": preview_id} if preview_id else {})}
            )
        return NormalizedEvent(THINKING, {"text": _truncate(text)})

    @staticmethod
    def chunk_text(update: dict[str, Any]) -> str:
        """The text an ``agent_message_chunk`` or ``agent_thought_chunk`` adds."""
        return _content_text(update.get("content"))


__all__ = ["AUTH_REQUIRED_CODE", "GrokRuntime"]
