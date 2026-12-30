"""Agents whose resident process is their Agent Client Protocol (ACP) mode over stdio.

Every agent here runs only on its owner's own vendor sign-in: it is given no key, no Base
URL and no MCP relay. :mod:`cloud_agent_host.runtimes.acp.session` speaks the protocol.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from cloud_agent_host.cli_connection import (
    EMPTY_RUNTIME_MCP_CONFIG,
    ExactBaseUrl,
    RuntimeConnectionUnsupportedError,
    RuntimeMCPConfig,
    SubscriptionBaseUrl,
)
from cloud_agent_host.runtimes.acp.failures import antigravity_failure, grok_error
from cloud_agent_host.runtimes.acp.reports import (
    antigravity_usage,
    grok_output,
    grok_retry,
    grok_usage,
)
from cloud_agent_shared.runtime_catalog import ANTIGRAVITY, GROK, MUSE
from cloud_agent_shared.subscriptions import (
    ANTIGRAVITY_SUBSCRIPTION,
    GROK_SUBSCRIPTION,
    MUSE_SUBSCRIPTION,
    SubscriptionVendor,
)

from ..base import AgentRuntime, RuntimeMCPUnavailableError

if TYPE_CHECKING:
    from collections.abc import Mapping


class AcpRuntime(AgentRuntime):
    """One agent CLI's ACP mode, one resident process per member.

    Each runs its tools without asking and asks no question mid-turn, as every agent in
    its sandbox does; the session answers a permission request that still arrives.
    """

    #: Whether ``session/resume`` and ``session/load`` carry ``session_meta`` too: for an
    #: agent that builds its system prompt in each process.
    meta_on_resume: ClassVar[bool] = False
    #: Whether the agent's argv names the turn's model; otherwise the session selects it.
    model_in_argv: ClassVar[bool] = True
    #: Whether the agent starts a turn of its own as it resumes a session whose last process was
    #: killed during a command.
    works_when_resumed: ClassVar[bool] = False
    #: Whether the agent names a session after what its owner asked for.
    names_sessions: ClassVar[bool] = True
    #: The vendor the CLI signs in to.
    vendor: ClassVar[SubscriptionVendor]
    #: The variable naming the member's own home for the chat, where its sessions are kept.
    home_env: ClassVar[str] = "XDG_DATA_HOME"
    extra_env: ClassVar[dict[str, str]] = {}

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
        model_base_url: ExactBaseUrl,
        credential: str,
        mcp_config: RuntimeMCPConfig = EMPTY_RUNTIME_MCP_CONFIG,
        reasoning_effort: str | None = None,
        session_state_dir: str | None = None,
        resume_session_id: str | None = None,
        activation_dir: str | None = None,
        config_dir: str | None = None,
        login_dir: str | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Build the agent's ACP process for the member whose home is ``config_dir``.

        The launch's sign-in check, not this, removes every variable that would outrank
        the owner's sign-in (the vendor's ``clear_env``).
        """
        del workdir, credential, session_state_dir, activation_dir, resume_session_id
        if not isinstance(model_base_url, SubscriptionBaseUrl):
            raise RuntimeConnectionUnsupportedError(
                f"{self.agent} runs only on its owner's own {self.vendor.account} sign-in"
            )
        if not config_dir:
            raise RuntimeConnectionUnsupportedError(
                f"{self.agent} needs its member's own home to keep its sessions in"
            )
        if mcp_config.server_ids:
            raise RuntimeMCPUnavailableError(
                f"runtime {self.name!r} cannot use MCP servers until its isolated relay path is enabled"
            )
        self._check_effort(reasoning_effort)
        argv = self.live_argv(model)
        if flag := self.vendor.login_dir_flag:
            if not login_dir:
                raise RuntimeConnectionUnsupportedError(
                    f"{self.agent} needs its member's login dir to keep its sign-in in"
                )
            argv += [flag, login_dir]
        return argv, {self.home_env: config_dir, **dict(self.vendor.cli_env), **self.extra_env}

    def live_argv(self, model: str) -> list[str]:
        """The agent's ACP process, running ``model``."""
        raise NotImplementedError

    def read_error(self, error: Any) -> Any:
        """The agent's JSON-RPC error, with the reason as its message."""
        return error

    def failure_notice(self, text: str) -> dict[str, Any] | None:
        """The error that ``text``, the last piece of the answer, reports instead of an answer."""
        return None

    def session_meta(self, instructions: str) -> dict[str, Any] | None:
        """``session/new``'s ``_meta`` carrying the platform's instructions, if the agent reads one.

        ``None`` has the session put them ahead of its first prompt instead.
        """
        return None

    def session_lost(self, error: Mapping[str, Any]) -> bool:
        """Whether an error answering a prompt says that the session itself is gone.

        Every other error, such as the vendor refusing the model request, leaves the session
        with what the failed turn did, and the next prompt goes on from there.
        """
        raise NotImplementedError

    def session_gone(self, error: Mapping[str, Any]) -> bool:
        """Whether an error answering a resume says that the agent's files hold no such session.

        Any other refusal, such as files that cannot be read now, can pass. The chat is kept,
        and its next message tries again.
        """
        raise NotImplementedError

    def session_elsewhere(self, error: Mapping[str, Any]) -> bool:
        """Whether an error answering a prompt says that only this process lacks the session."""
        return False

    def prompt_usage(self, line: Mapping[str, Any]) -> dict[str, int] | None:
        """The tokens one prompt spent, if ``line`` reports them."""
        return None

    def model_retry(self, line: Mapping[str, Any]) -> dict[str, Any] | None:
        """The notice that a failed model request is sent again, if ``line`` reports it."""
        return None

    def tool_output(self, raw: object) -> str | None:
        """A finished call's output where its content has none, or not all of it."""
        return None


class GrokRuntime(AcpRuntime):
    """Grok Build (``grok agent stdio``).

    ``--no-leader`` keeps the member's process its own: Grok can otherwise hand sessions to
    a leader process that a sibling would share. Without ``--trust`` a repository's own
    ``.grok`` configuration (its MCP servers and plugins) is not loaded.
    """

    name = GROK.name
    binary = "grok"
    definition = GROK
    vendor = GROK_SUBSCRIPTION
    home_env = "GROK_HOME"
    extra_env: ClassVar[dict[str, str]] = {"GROK_ASK_USER_QUESTION": "0"}
    #: How the ``data`` of an error that lost the session begins.
    _SESSION_LOST = (
        "unknown session id",
        "session failed to respond",
        "failed to dispatch prompt to session",
    )

    def live_argv(self, model: str) -> list[str]:
        """The stdio agent with every tool allowed."""
        return [self.binary, "agent", "--no-leader", "--always-approve", "--model", model, "stdio"]

    def read_error(self, error: Any) -> Any:
        """With the reason and a refused login from its data."""
        return grok_error(error)

    def session_meta(self, instructions: str) -> dict[str, Any] | None:
        """``_meta.rules``, which Grok folds into the session's system prompt."""
        return {"rules": instructions}

    def session_lost(self, error: Mapping[str, Any]) -> bool:
        """The process holds no such session, or the session's own task has ended (1.0.92).

        Only the error's text says so: a refused model request has the same codes.
        """
        return str(error.get("data") or "").startswith(self._SESSION_LOST)

    def session_gone(self, error: Mapping[str, Any]) -> bool:
        """The session's directory does not exist (1.0.92)."""
        data = error.get("data")
        return isinstance(data, dict) and data.get("code") == "FS_NOT_FOUND"

    def prompt_usage(self, line: Mapping[str, Any]) -> dict[str, int] | None:
        """From the notification that ends a prompt."""
        return grok_usage(line, self.session_id)

    def model_retry(self, line: Mapping[str, Any]) -> dict[str, Any] | None:
        """From ``retry_state``."""
        return grok_retry(line)

    def tool_output(self, raw: object) -> str | None:
        """From ``rawOutput``."""
        return grok_output(raw)


class MuseRuntime(AcpRuntime):
    """Muse Code (``muse acp``).

    ``--provider meta`` keeps it on its owner's Meta sign-in, whatever its settings say.
    Its own sandbox would need privileges the chat's does not grant. Without
    ``--trust-workspace`` a repository's own rules, skills and MCP servers are not loaded.
    Its workflows are off: one goes on after the turn that started it, neither shown nor ended
    by ``session/cancel`` (1.4.25).
    """

    name = MUSE.name
    binary = "muse"
    definition = MUSE
    vendor = MUSE_SUBSCRIPTION
    #: The writer's lease is held elsewhere, several logs match, or the session is not loaded.
    _SESSION_ELSEWHERE = (-32021, -32022, -32024)
    #: It draws two random words as the session opens, before the first prompt (1.4.25).
    names_sessions = False

    def live_argv(self, model: str) -> list[str]:
        """The ACP mode, its own sandbox, questions and workflows off."""
        return [
            self.binary,
            "acp",
            "--provider",
            "meta",
            "--model",
            model,
            "--disable-sandbox",
            "--disable-request-user-input",
            "--config",
            'run.workflow_trigger_mode="off"',
        ]

    def session_lost(self, error: Mapping[str, Any]) -> bool:
        """``sessionNotFound``, or the session's log was deleted (1.4.25)."""
        data = error.get("data")
        reason = data.get("reason") if isinstance(data, dict) else None
        return error.get("code") == -32020 or reason == "session_log_lost"

    def session_gone(self, error: Mapping[str, Any]) -> bool:
        """``sessionNotFound`` (1.4.25)."""
        return error.get("code") == -32020

    def session_elsewhere(self, error: Mapping[str, Any]) -> bool:
        """Another process writes the session's log, or this one has not loaded it (1.4.25).

        This process answers every later prompt the same way; a new one resumes the session.
        """
        return error.get("code") in self._SESSION_ELSEWHERE


class AntigravityRuntime(AcpRuntime):
    """Antigravity (``agy acp``).

    Its state dir (``--gemini-dir``) is the member's login dir, on tmpfs, since it replaces
    its Google token there by renaming over it (1.5.25). Its conversations are links from
    there to the chat's own data home on disk (``ANTIGRAVITY_SUBSCRIPTION.session_dirs``).
    """

    name = ANTIGRAVITY.name
    binary = "agy"
    definition = ANTIGRAVITY
    vendor = ANTIGRAVITY_SUBSCRIPTION
    meta_on_resume = True
    model_in_argv = False
    works_when_resumed = True

    def live_argv(self, model: str) -> list[str]:
        """The ACP mode, which takes no model, with its tools allowed and its telemetry off."""
        return [self.binary, "acp", "--dangerously-skip-permissions", "--disable-telemetry"]

    def failure_notice(self, text: str) -> dict[str, Any] | None:
        """The notice Antigravity ends a failed turn with."""
        return antigravity_failure(text)

    def session_meta(self, instructions: str) -> dict[str, Any] | None:
        """``_meta.antigravity.systemPrompt.append``."""
        return {"antigravity": {"systemPrompt": {"append": instructions}}}

    def session_lost(self, error: Mapping[str, Any]) -> bool:
        """``Session not found`` (1.5.25)."""
        return error.get("code") == -32002

    def session_gone(self, error: Mapping[str, Any]) -> bool:
        """``Session not found``, which only ``session/load`` answers (1.5.25)."""
        return error.get("code") == -32002

    def prompt_usage(self, line: Mapping[str, Any]) -> dict[str, int] | None:
        """From the prompt's answer."""
        return antigravity_usage(line)
