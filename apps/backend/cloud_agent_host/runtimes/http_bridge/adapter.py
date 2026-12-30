"""The OpenCode family: a CLI's ``serve`` behind the reviewed stdlib HTTP bridge."""

from __future__ import annotations

from cloud_agent_host.cli_connection import EMPTY_RUNTIME_MCP_CONFIG, ExactBaseUrl, RuntimeMCPConfig
from cloud_agent_shared.runtime_catalog import KILO, OPENCODE

from ..base import AgentRuntime


class HttpBridgeRuntime(AgentRuntime):
    """A CLI of the OpenCode family, driven through ``http-agent-live-bridge``.

    The image's ``<name>-freeinference`` wrapper writes the CLI's provider config from
    ``<NAME>_*`` variables, since the CLI ignores ``OPENAI_BASE_URL``, and turns off its
    project config, models.dev fetch and phone-home. The bridge runs the CLI's ``serve``.
    """

    def __init__(self) -> None:
        """Remember the CLI's native session id."""
        self.session_id: str | None = None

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
    ) -> tuple[list[str], dict[str, str]]:
        """Launch the reviewed stdlib bridge around the CLI's ``serve``."""
        effort = self._check_effort(reasoning_effort)
        env = self._wrapper_env(model_base_url, credential, mcp_config)
        prefix = self.name.upper()
        env[f"{prefix}_GATEWAY_MODEL"] = model
        env[f"{prefix}_FREEINFERENCE_CONFIG_DIR"] = (
            activation_dir or f"/run/agent-activation/{self.name}"
        )
        if session_state_dir:
            # Every XDG root, so all native continuation data stays in /agent-state.
            for root in ("data", "config", "cache", "state"):
                env[f"XDG_{root.upper()}_HOME"] = f"{session_state_dir}/{self.name}/{root}"
        if effort is not None:
            # The CLI has no flag for it: the wrapper writes it into the provider config.
            env[f"{prefix}_GATEWAY_REASONING_EFFORT"] = effort
        if resume_session_id:
            env["AGENT_LIVE_SESSION_ID"] = resume_session_id
        env["AGENT_LIVE_WORKDIR"] = workdir
        return ["http-agent-live-bridge", self.name], env


class OpencodeRuntime(HttpBridgeRuntime):
    """OpenCode, through the ``opencode-freeinference`` wrapper."""

    name = OPENCODE.name
    binary = "opencode-freeinference"
    definition = OPENCODE


class KiloRuntime(HttpBridgeRuntime):
    """Kilo Code, an OpenCode fork, through the ``kilo-freeinference`` wrapper."""

    name = KILO.name
    binary = "kilo-freeinference"
    definition = KILO
