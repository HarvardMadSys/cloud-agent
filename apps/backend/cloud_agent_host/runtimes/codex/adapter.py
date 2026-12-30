"""Codex app-server invocation: provider flags, the MCP relay entry and effort."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from cloud_agent_host.cli_connection import (
    EMPTY_RUNTIME_MCP_CONFIG,
    ExactBaseUrl,
    ResponsesViaChatUrl,
    RuntimeConnectionUnsupportedError,
    RuntimeMCPConfig,
    SubscriptionBaseUrl,
    compat_launch,
    openai_base_url,
)
from cloud_agent_host.container.sandbox import RUNTIME_BIN_ROOT
from cloud_agent_host.observe.tool_windows import HOOK_PHASES, HOOK_TIMEOUT_S, hook_command
from cloud_agent_host.shortened_record import ShortenedRecord
from cloud_agent_shared.protocol_compat import (
    CATALOG_PLACEHOLDER,
    ORIGIN_PLACEHOLDER,
    TOKEN_PLACEHOLDER,
)
from cloud_agent_shared.runtime_catalog import CODEX
from cloud_agent_shared.sandbox_mcp import SANDBOX_MCP_SERVER_NAME, SANDBOX_TOOLS_LIMIT_S

from ..base import MCP_TOKEN_ENV, AgentRuntime


@dataclass(frozen=True)
class ReviewedShim:
    """One ``bin/codex.js`` of the npm package, whose work :data:`NATIVE_LAUNCH` does.

    ``sha256`` names the file's exact bytes, ``releases`` the first and last release known
    to ship them, and ``clears`` the inherited flags the shim removes first, which is all
    these shims differ in.
    """

    sha256: str
    releases: tuple[str, str]
    clears: tuple[str, ...]


_MANAGED_BY = (
    "CODEX_MANAGED_BY_NPM",
    "CODEX_MANAGED_BY_BUN",
    "CODEX_MANAGED_BY_PNPM",
    "CODEX_MANAGED_BY_VITE_PLUS",
)

#: The shims the launch replaces. Each picks ``vendor/<triple>/bin/codex`` from the
#: platform package, leaves ``PATH`` alone and sets only ``CODEX_MANAGED_PACKAGE_ROOT`` and
#: one ``CODEX_MANAGED_BY_*`` flag. Read a new release's ``bin/codex.js`` against that
#: before adding its digest; an unlisted shim runs as it is.
REVIEWED_SHIMS = (
    ReviewedShim(
        "d3be844c45c4fd89392536e56e1010963f94785592596b50cd0c45bb8a341406",
        ("0.138.0", "0.143.0"),
        clears=(),
    ),
    ReviewedShim(
        "134063e133f0b4244fa3b251acf973d4fe4b4aeeacbdc135211bf480f59f1477",
        ("0.144.0", "0.152.1"),
        clears=_MANAGED_BY[:3],
    ),
    ReviewedShim(
        "61b0194f3bb6534439c8d26a3ed57d0805f84b884588b761795323eeb92fcf70",
        ("0.153.0", "0.165.0"),
        clears=_MANAGED_BY,
    ),
    ReviewedShim(
        "e14fc83739c13c1074b12bd1acce4010c893c7f6fbfc1593b4a31d74cabb57af",
        ("0.166.0", "0.166.0"),
        clears=_MANAGED_BY,
    ),
    ReviewedShim(
        "2df5872e22d0da48d1a4bcc4791ce30ae7e00f9b9214b2dd261ba6d9baae590b",
        ("0.174.0", "0.174.0"),
        clears=_MANAGED_BY,
    ),
)

_NATIVE_LAUNCH = r"""CODEX_LAUNCH_PREFIX=__PREFIX__
CODEX_LAUNCH_SHIM=$(command -v "$0") \
&& CODEX_LAUNCH_SHIM=$(readlink -f -- "$CODEX_LAUNCH_SHIM") || exec "$0" "$@"
CODEX_LAUNCH_ROOT=${CODEX_LAUNCH_SHIM#"$CODEX_LAUNCH_PREFIX"}
CODEX_LAUNCH_ROOT=$CODEX_LAUNCH_PREFIX${CODEX_LAUNCH_ROOT%%/*}/lib/node_modules/@openai/codex
[ "$CODEX_LAUNCH_SHIM" = "$CODEX_LAUNCH_ROOT/bin/codex.js" ] || exec "$0" "$@"
case $(uname -m) in
x86_64) CODEX_LAUNCH_TARGET=x64/x86_64-unknown-linux-musl ;;
aarch64) CODEX_LAUNCH_TARGET=arm64/aarch64-unknown-linux-musl ;;
*) exec "$0" "$@" ;;
esac
CODEX_LAUNCH_PACKAGE=$CODEX_LAUNCH_ROOT/node_modules/@openai/codex-linux-${CODEX_LAUNCH_TARGET%/*}
CODEX_LAUNCH_NATIVE=$CODEX_LAUNCH_PACKAGE/vendor/${CODEX_LAUNCH_TARGET#*/}/bin/codex
[ -f "$CODEX_LAUNCH_PACKAGE/package.json" ] && [ -f "$CODEX_LAUNCH_NATIVE" ] \
&& [ -x "$CODEX_LAUNCH_NATIVE" ] || exec "$0" "$@"
CODEX_LAUNCH_SUM=$(sha256sum < "$CODEX_LAUNCH_SHIM") || exec "$0" "$@"
case ${CODEX_LAUNCH_SUM%% *} in
__REVIEWED__*) exec "$0" "$@" ;;
esac
case ${npm_config_user_agent-} in
bun/* | *[!0-9A-Z_a-z]bun/*) export CODEX_MANAGED_BY_BUN=1 ;;
*) case ${npm_execpath-} in
    *bun*) export CODEX_MANAGED_BY_BUN=1 ;;
    *) export CODEX_MANAGED_BY_NPM=1 ;;
    esac ;;
esac
export CODEX_MANAGED_PACKAGE_ROOT="$CODEX_LAUNCH_ROOT"
exec "$CODEX_LAUNCH_NATIVE" "$@"
"""


def _reviewed_case(shim: ReviewedShim) -> str:
    clears = f"unset {' '.join(shim.clears)} " if shim.clears else ""
    return f"{shim.sha256}) {clears};;\n"


#: How a Codex member starts: ``sh`` resolves ``codex`` on ``PATH``, which selects the
#: version, then execs that version's native binary in place of the npm package's Node
#: shim, which costs every start a Node process and about 44 ms.
#:
#: Only when ``codex`` resolves into the npm install under ``/opt/runtimes/codex/<version>``,
#: its shim is byte for byte one in :data:`REVIEWED_SHIMS`, and the binary that shim would
#: pick is in place; anything else execs ``codex`` itself. The binary gets the environment
#: the shim would give it: the npm flag, or the Bun one by the shim's own test. (Its pnpm and
#: Vite+ tests never match an npm install.)
#:
#: Exec, not a child: the PID file, the signals and the exit status are the binary's own.
#: The variables are named ``CODEX_LAUNCH_*`` because an owner's environment can hold no
#: ``CODEX_`` name (``environment.validate_name``), so none shadows one of theirs.
NATIVE_LAUNCH = _NATIVE_LAUNCH.replace("__PREFIX__", f"{RUNTIME_BIN_ROOT}/{CODEX.name}/").replace(
    "__REVIEWED__", "".join(_reviewed_case(shim) for shim in REVIEWED_SHIMS)
)
#: What every Codex launch starts with; the binary's name follows as ``$0``.
NATIVE_LAUNCHER = ("/bin/sh", "-c", NATIVE_LAUNCH)


#: Codex's hook names for the tools a turn reports: a command, and an MCP server's tool.
_HOOKED_TOOLS = "^(Bash|mcp__.*)$"
_HOOK_KEYS = {"PreToolUse": "pre_tool_use", "PostToolUse": "post_tool_use"}


def tool_hook_args() -> list[str]:
    """The hooks that mark a call's boundaries, as ``-c`` overrides.

    Codex announces a command, and starts its duration, only after its process has started
    (0.138.0 to 0.174.0), so without these a short command has run before its window opens.

    Codex runs a hook given this way only if its trusted hash is given too: the SHA-256 of its
    definition as compact JSON with sorted keys. A release that computes it otherwise skips these
    hooks, and its calls keep the window of their own events. Trusting these two by hash trusts
    no hook of the repository's.
    """
    args: list[str] = []
    trusted: list[str] = []
    for event, phase in HOOK_PHASES:
        command = hook_command(phase)
        definition = {
            "event_name": _HOOK_KEYS[event],
            "matcher": _HOOKED_TOOLS,
            "hooks": [
                {"type": "command", "command": command, "timeout": HOOK_TIMEOUT_S, "async": False}
            ],
        }
        digest = hashlib.sha256(
            json.dumps(definition, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        # A JSON string is a TOML one too.
        args += [
            "-c",
            f"hooks.{event}=[{{matcher={json.dumps(_HOOKED_TOOLS)}, hooks=[{{"
            f'type="command", command={json.dumps(command)}, timeout={HOOK_TIMEOUT_S}}}]}}]',
        ]
        trusted.append(
            f'"/<session-flags>/config.toml:{_HOOK_KEYS[event]}:0:0"='
            f'{{trusted_hash="sha256:{digest}"}}'
        )
    return [*args, "-c", f"hooks.state={{{', '.join(trusted)}}}"]


class CodexRuntime(AgentRuntime):
    """OpenAI Codex's ``app-server``, over stdio, configured by command-line flags alone."""

    name = CODEX.name
    binary = "codex"
    definition = CODEX

    #: The provider id of a model connection, and Codex's own, which a ChatGPT sign-in runs
    #: on. The session's thread RPCs name them.
    PROVIDER = "hybridinference"
    SUBSCRIPTION_PROVIDER = "openai"

    #: From 0.174.0 Codex retries a failed connection without end by default, so a turn
    #: whose upstream is down would wait out the whole turn limit. Off, it gets the bounded
    #: retries every other failure gets.
    #: And without the second, off by default in 0.174.0, Codex offers the model a tool for
    #: asking the owner a question, and refuses every call of it. The third keeps Codex from
    #: writing in each new process that this feature is under development.
    LAUNCH_ARGS = (
        "-c",
        "features.unbounded_connection_retries=false",
        "-c",
        "features.default_mode_request_user_input=true",
        "-c",
        "suppress_unstable_features_warning=true",
    )

    #: No hosted ``web_search`` tool and no model that Codex knows by name, whose tools have
    #: forms of their own: only a Responses provider takes these, and the helper refuses them.
    TRANSLATED_ARGS = (
        "-c",
        'web_search="disabled"',
        "-c",
        f'model_catalog_json="{CATALOG_PLACEHOLDER}"',
    )

    #: Further tries of one request after a connection failure or a 5xx, four by default. Codex
    #: starts a request it gave up five more times, so a lasting failure gets up to 42 tries in
    #: about 70 seconds, not 30 in about 20, on the owner's own connection too: it has no
    #: setting for connection failures alone. A control-plane release keeps the model relay away
    #: until its slowest service has stopped, which can take 90 seconds, so this covers most
    #: releases and not all.
    REQUEST_MAX_RETRIES = 6

    #: The window Codex takes for a model it does not know, of which it uses 95%. It also starts
    #: from this size, or a larger one, for each model it knows.
    ASSUMED_CONTEXT_WINDOW = 272_000
    #: Codex's own instructions and tools take about 11,000 tokens. Told a window not far above
    #: that, it would compact at every message.
    MIN_CONTEXT_WINDOW = 16_000

    def __init__(self) -> None:
        """Remember the native thread locator the app-server announces."""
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
        """Build the stdio app-server transport.

        The thread, its model and its working directory are RPCs after the handshake. The
        root-owned MCP allowlist installed before launch is the final policy layer.
        """
        del workdir, resume_session_id, activation_dir
        if isinstance(model_base_url, SubscriptionBaseUrl):
            return self._subscription_launch(
                mcp_config=mcp_config,
                reasoning_effort=reasoning_effort,
                session_state_dir=session_state_dir,
            )
        translated = isinstance(model_base_url, ResponsesViaChatUrl)
        base_url = f"{ORIGIN_PLACEHOLDER}/v1" if translated else openai_base_url(model_base_url)
        cli_credential = TOKEN_PLACEHOLDER if translated else credential
        provider = f"model_providers.{self.PROVIDER}"
        argv = [
            *NATIVE_LAUNCHER,
            self.binary,
            *self.effort_args(reasoning_effort),
            *self.LAUNCH_ARGS,
            *tool_hook_args(),
            *(self.TRANSLATED_ARGS if translated else ()),
            *self._mcp_args(mcp_config),
            "-c",
            f'model_provider="{self.PROVIDER}"',
            "-c",
            f'{provider}.name="HybridInference"',
            "-c",
            f"{provider}.base_url={json.dumps(base_url)}",
            "-c",
            f'{provider}.env_key="CODEX_API_KEY"',
            "-c",
            f'{provider}.wire_api="responses"',
            "-c",
            f"{provider}.request_max_retries={self.REQUEST_MAX_RETRIES}",
            "app-server",
        ]
        env = {
            "CODEX_API_KEY": cli_credential,
            MCP_TOKEN_ENV: mcp_config.credential,
            "OPENAI_BASE_URL": base_url,
            "OPENAI_API_KEY": cli_credential,
        }
        if session_state_dir:
            env["CODEX_HOME"] = session_state_dir
        if isinstance(model_base_url, ResponsesViaChatUrl):
            return compat_launch(
                argv,
                env,
                model_base_url,
                credential,
                model=model,
                reasoning_effort=reasoning_effort,
            )
        return argv, env

    def _subscription_launch(
        self,
        *,
        mcp_config: RuntimeMCPConfig,
        reasoning_effort: str | None,
        session_state_dir: str | None,
    ) -> tuple[list[str], dict[str, str]]:
        """The app-server on the ChatGPT login stored in the member's own ``CODEX_HOME``.

        No key or URL: any variable that outranks that login must stay unset
        (``CODEX_SUBSCRIPTION.clear_env``).
        """
        if not session_state_dir:
            raise RuntimeConnectionUnsupportedError(
                "a turn on a ChatGPT subscription needs its member's own Codex home"
            )
        argv = [
            *NATIVE_LAUNCHER,
            self.binary,
            *self.effort_args(reasoning_effort),
            *self.LAUNCH_ARGS,
            *tool_hook_args(),
            *self._mcp_args(mcp_config),
            "-c",
            f'model_provider="{self.SUBSCRIPTION_PROVIDER}"',
            # The stored login stays the method even if a key is ever set.
            "-c",
            'forced_login_method="chatgpt"',
            "app-server",
        ]
        return argv, {MCP_TOKEN_ENV: mcp_config.credential, "CODEX_HOME": session_state_dir}

    def shorten_line(self, start: str) -> ShortenedRecord:
        """Any record less its large values, such as the text of a file a patch deleted.

        A patch of very many files keeps their names longer than their diffs.
        """
        del start
        return ShortenedRecord(first_to_go="diff")

    def _mcp_args(self, config: RuntimeMCPConfig) -> list[str]:
        """The authenticated relay entry, as a ``-c`` override; empty without servers."""
        entries = []
        for name, url in self.relay_urls(config).items():
            # The owner's own sandbox servers may fail to start without stopping the turn,
            # and a first start may install a package.
            startup = (
                f"required = false, startup_timeout_sec = {SANDBOX_TOOLS_LIMIT_S}"
                if name == SANDBOX_MCP_SERVER_NAME
                else "required = true, startup_timeout_sec = 30"
            )
            entries.append(
                f"{name} = {{ url = {json.dumps(url)}, "
                f'bearer_token_env_var = "{MCP_TOKEN_ENV}", '
                f"{startup}, tool_timeout_sec = 1560 }}"
            )
        return ["-c", "mcp_servers = { " + ", ".join(entries) + " }"]

    def context_config(self, length: int | None) -> dict[str, int]:
        """The thread settings that make Codex compact before ``length`` tokens are full.

        Codex compacts by the window it assumes, never because a provider refused a request, so
        a chat on a smaller model would fail for good once it is full. A size from the assumed
        one up is left out: it changes nothing for a model Codex does not know, and would raise
        the window Codex chose for one it does.
        """
        if length is None or not self.MIN_CONTEXT_WINDOW <= length < self.ASSUMED_CONTEXT_WINDOW:
            return {}
        return {"model_context_window": length}

    def effort_args(self, effort: str | None) -> list[str]:
        """Express effort as a ``-c model_reasoning_effort`` override."""
        if self._check_effort(effort) is None:
            return []
        return ["-c", f'model_reasoning_effort="{effort}"']
