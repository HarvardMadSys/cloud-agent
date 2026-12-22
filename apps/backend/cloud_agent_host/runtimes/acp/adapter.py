"""Agents whose resident process is their Agent Client Protocol (ACP) mode over stdio.

ACP is JSON-RPC 2.0, one message per line. The client (this host) starts a
session with ``session/new`` or picks one up with ``session/load``, sends each
turn as ``session/prompt``, and reads the agent's progress from
``session/update`` notifications until the prompt's own response says why the
turn stopped. :mod:`cloud_agent_host.runtimes.acp.session` speaks it; this
module builds each agent's process and maps one update onto the platform's
events.

Every agent here runs only on its owner's own vendor sign-in
(``SubscriptionBaseUrl``): it is given no key, no Base URL and no MCP relay.
Verified with an empty home: Grok Build 1.0.92, Muse Code 1.4.25 and
Antigravity 1.5.25 all answer ``initialize`` without a sign-in, and then
``session/new`` with the JSON-RPC error ``-32000``.
"""

from __future__ import annotations

from typing import Any, ClassVar

from cloud_agent_shared.runtime_catalog import ANTIGRAVITY, GROK, MUSE, RuntimeDefinition
from cloud_agent_shared.subscriptions import (
    ANTIGRAVITY_SUBSCRIPTION,
    GROK_SUBSCRIPTION,
    MUSE_SUBSCRIPTION,
    SubscriptionVendor,
)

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
    cut_by_runner,
    one_of,
)
from ..unreadable import unreadable

#: The JSON-RPC error ACP answers a session request with when nobody is signed in.
AUTH_REQUIRED_CODE = -32000
#: How much reasoning a block keeps: the platform stores no more of it.
THINKING_CHARS = 4000
#: How much of a tool's output its result keeps.
_TOOL_OUTPUT_CHARS = 4000

#: Tool call states after which a call has its result.
_FINISHED_TOOL_STATES = frozenset({"completed", "failed"})


def _content_text(content: Any) -> str:
    """The text of an ACP content block, or of a list of them; nothing else is text.

    An agent chooses how deep the lists it sends nest, so the walk keeps its
    own stack rather than recursing, and takes each list's blocks in order.
    """
    texts: list[str] = []
    pending = [content]
    while pending:
        block = pending.pop()
        if isinstance(block, list):
            pending.extend(reversed(block))
        elif not isinstance(block, dict):
            continue
        elif block.get("type") == "text":
            texts.append(str(block.get("text") or ""))
        # A tool call's content wraps its block: {"type": "content", "content": {...}}.
        elif block.get("type") == "content":
            pending.append(block.get("content"))
        elif block.get("type") == "diff":
            texts.append(f"{block.get('path') or ''} changed")
    return "".join(texts)


def unreadable_content(update: dict[str, Any]) -> str | None:
    """What keeps the text of a chunk's content, a block or a list of them, from being read."""
    problem = unreadable(update, "content", dict, list)
    pending = [update.get("content")]
    while problem is None and pending:
        block = pending.pop()
        if isinstance(block, list):
            pending.extend(block)
        elif isinstance(block, dict):
            problem = unreadable(block, "type", str)
            if problem is None and block.get("type") == "text":
                problem = unreadable(block, "text", str)
            elif problem is None and block.get("type") == "content":
                problem = unreadable(block, "content", dict, list)
                pending.append(block.get("content"))
        elif block is not None or "content" in update:
            problem = "a block of its content is not an object"
    return problem


class AcpRuntime(AgentRuntime):
    """One agent CLI's ACP mode, one resident process per member.

    Each agent names its catalog entry and the vendor it signs in to, and
    builds its own argv and environment around the member's own home
    (``config_dir``): everything else, the protocol included, is shared.
    """

    #: Whether ``session/resume`` and ``session/load`` carry ``session_meta``
    #: as ``session/new`` does: for an agent that builds its system prompt in
    #: each process rather than keeping it with the session.
    meta_on_resume: ClassVar[bool] = False

    #: Whether the agent's argv names the turn's model. One whose argv cannot
    #: has the session select it from the models it lists, with
    #: ``session/set_model``; one started on its model is never moved by them.
    model_in_argv: ClassVar[bool] = True

    #: The agent's catalog entry, and the vendor its CLI signs in to.
    definition: ClassVar[RuntimeDefinition]
    vendor: ClassVar[SubscriptionVendor]

    def __init__(self) -> None:
        """Remember this member's native ACP session id."""
        self.session_id: str | None = None

    @property
    def agent(self) -> str:
        """The agent, as people name it."""
        return self.vendor.agent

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
        login_dir: str | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Build the agent's ACP process for the member whose home is ``config_dir``.

        The session, not the argv, names a resumed session (``session/load``).
        An agent whose vendor names its state dir with a flag
        (``login_dir_flag``) is given the member's login dir with it.
        """
        del workdir, credential, provides_isolation, session_state_dir, activation_dir
        del resume_session_id
        if not isinstance(model_base_url, SubscriptionBaseUrl):
            raise RuntimeConnectionUnsupportedError(
                f"{self.agent} runs only on its owner's own {self.vendor.account} sign-in"
            )
        if not config_dir:
            raise RuntimeConnectionUnsupportedError(
                f"{self.agent} needs its member's own home to keep its sessions in"
            )
        flag = self.vendor.login_dir_flag
        if flag and not login_dir:
            raise RuntimeConnectionUnsupportedError(
                f"{self.agent} needs its member's login dir to keep its sign-in in"
            )
        self._require_empty_mcp_config(mcp_config)
        self._check_effort(reasoning_effort)
        # Nothing that would outrank the owner's sign-in: the launch's sign-in
        # check removes every name in the vendor's ``clear_env`` from the whole
        # environment, the owner's own variables included.
        argv = self.live_argv(model)
        if flag and login_dir:
            argv = [*argv, flag, login_dir]
        return argv, self.live_env(config_dir)

    def live_argv(self, model: str) -> list[str]:
        """The agent's ACP process, running ``model``."""
        raise NotImplementedError

    def live_env(self, home: str) -> dict[str, str]:
        """What the agent's process adds to its environment, given its member's home."""
        raise NotImplementedError

    def session_meta(self, instructions: str) -> dict[str, Any] | None:
        """``session/new``'s ``_meta`` carrying the platform's instructions, if the agent reads one.

        ``None`` for an agent with no such field: the session then puts the
        instructions ahead of its first prompt instead.
        """
        del instructions
        return None

    def parse_event(self, line: str) -> NormalizedEvent | None:
        """Lines are mapped by the session, which holds the turn's state."""
        del line
        return None

    def capabilities(self) -> RuntimeCapabilities:
        """No MCP relay yet; a reasoning level only where the session takes one (Antigravity)."""
        return RuntimeCapabilities(
            mcp=self.definition.mcp, reasoning_efforts=self.definition.reasoning_efforts
        )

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
            cut_by_runner(
                {
                    "tool_use_id": update.get("toolCallId"),
                    "name": name[:200],
                    "is_error": update.get("status") == "failed",
                    "content": content,
                },
                content=_TOOL_OUTPUT_CHARS,
            ),
        )

    @staticmethod
    def finished(update: dict[str, Any]) -> bool:
        """Whether a tool call update carries the call's final state."""
        return one_of(update.get("status"), _FINISHED_TOOL_STATES)

    @staticmethod
    def text_event(kind: str, text: str, preview_id: str | None = None) -> NormalizedEvent:
        """One whole answer (``message``) or reasoning (``thinking``) block."""
        if kind == MESSAGE:
            return NormalizedEvent(
                MESSAGE, {"text": text, **({"preview_id": preview_id} if preview_id else {})}
            )
        return NormalizedEvent(THINKING, cut_by_runner({"text": text}, text=THINKING_CHARS))

    @staticmethod
    def chunk_text(update: dict[str, Any]) -> str:
        """The text an ``agent_message_chunk`` or ``agent_thought_chunk`` adds."""
        return _content_text(update.get("content"))


class GrokRuntime(AcpRuntime):
    """Grok Build (``grok agent stdio``).

    ``--no-leader`` keeps the member's process its own: Grok can otherwise
    hand sessions to a shared leader process, which a sibling member would
    share. ``--always-approve`` runs its tools without asking, as every other
    agent here runs in its sandbox; a permission request that still arrives
    is answered by the session. It is not given ``--trust``, so a repository's
    own ``.grok`` configuration (its MCP servers and plugins) is not loaded at
    startup. The platform's instructions reach it as ``_meta.rules`` on
    ``session/new``, which Grok folds into the session's system prompt.
    """

    name = GROK.name
    binary = "grok"
    definition = GROK
    vendor = GROK_SUBSCRIPTION

    def live_argv(self, model: str) -> list[str]:
        """``grok agent --no-leader --always-approve --model <model> stdio``."""
        return [self.binary, "agent", "--no-leader", "--always-approve", "--model", model, "stdio"]

    def live_env(self, home: str) -> dict[str, str]:
        """Its own home, its lock to the sign-in, and no question asked mid-turn."""
        return {
            "GROK_HOME": home,
            # No API key, whatever the config says; no self-update.
            **dict(GROK_SUBSCRIPTION.cli_env),
            # Nobody is at the sandbox to answer a question mid-turn: the
            # agent decides, and the owner steers with the next message.
            "GROK_ASK_USER_QUESTION": "0",
        }

    def session_meta(self, instructions: str) -> dict[str, Any] | None:
        """Grok Build's ``_meta.rules``."""
        return {"rules": instructions}


class MuseRuntime(AcpRuntime):
    """Muse Code (``muse acp``).

    ``--provider meta`` keeps it on its owner's Meta sign-in, whatever its
    settings say. ``--disable-sandbox`` leaves isolation to the chat's own
    sandbox, as every agent here: Muse's would need privileges that sandbox
    does not grant. ``--disable-request-user-input``: nobody is at the sandbox
    to answer a question mid-turn, and a permission request is answered by the
    session. It is not given ``--trust-workspace``, so a repository's own Muse
    rules, skills and MCP servers are not loaded (1.4.25). Muse Code reads no
    instructions from ``session/new``, so the session puts the platform's
    ahead of the first prompt of a new session.

    Its data home (``XDG_DATA_HOME``), where its sessions are kept, is the
    member's own home for this chat; its configuration, the login included,
    is in the member's login dir (``MUSE_SUBSCRIPTION.login_dir_env``).
    """

    name = MUSE.name
    binary = "muse"
    definition = MUSE
    vendor = MUSE_SUBSCRIPTION

    def live_argv(self, model: str) -> list[str]:
        """``muse acp --provider meta --model <model>``, its own sandbox and questions off."""
        return [
            self.binary,
            "acp",
            "--provider",
            "meta",
            "--model",
            model,
            "--disable-sandbox",
            "--disable-request-user-input",
        ]

    def live_env(self, home: str) -> dict[str, str]:
        """Its data home, this chat's own."""
        return {"XDG_DATA_HOME": home, **dict(MUSE_SUBSCRIPTION.cli_env)}


class AntigravityRuntime(AcpRuntime):
    """Antigravity (``agy acp``).

    ``--dangerously-skip-permissions`` runs its tools without asking, as every
    other agent here runs in its sandbox; a permission request that still
    arrives is answered by the session. ``--disable-telemetry`` sends Google
    none of the chat's usage beyond its requests. Antigravity takes no model in
    its argv in ACP mode: the session selects the turn's (its model option, or
    ``session/set_model``). The platform's instructions reach it as
    ``_meta.antigravity.systemPrompt.append``, which it adds to the system
    prompt it builds in each process: on ``session/new`` and on resuming.

    Its state dir (``--gemini-dir``) is the member's login dir, on tmpfs: it
    keeps its Google token there among its settings and its index of
    conversations, and replaces each by renaming a new file over it (1.5.25).
    Its conversations, which a later process of the chat resumes, are links
    from there to this chat's own data home on the sandbox's disk
    (``ANTIGRAVITY_SUBSCRIPTION.session_dirs``).
    """

    name = ANTIGRAVITY.name
    binary = "agy"
    definition = ANTIGRAVITY
    vendor = ANTIGRAVITY_SUBSCRIPTION
    meta_on_resume = True
    model_in_argv = False

    def live_argv(self, model: str) -> list[str]:
        """``agy acp``, its tools allowed and its telemetry off; the session selects ``model``."""
        del model
        return [self.binary, "acp", "--dangerously-skip-permissions", "--disable-telemetry"]

    def live_env(self, home: str) -> dict[str, str]:
        """Its data home, this chat's own, and its pinned release."""
        return {"XDG_DATA_HOME": home, **dict(ANTIGRAVITY_SUBSCRIPTION.cli_env)}

    def session_meta(self, instructions: str) -> dict[str, Any] | None:
        """Antigravity's ``_meta.antigravity.systemPrompt.append``."""
        return {"antigravity": {"systemPrompt": {"append": instructions}}}


__all__ = [
    "AUTH_REQUIRED_CODE",
    "AcpRuntime",
    "AntigravityRuntime",
    "GrokRuntime",
    "MuseRuntime",
    "unreadable_content",
]
