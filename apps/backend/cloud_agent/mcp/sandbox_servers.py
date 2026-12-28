"""A ``sandbox`` connection, as a claim hands it to the host.

The relay never dials one. Its launch is checked again here, as a row is only as
current as the rules it was saved under, and its sealed keys are opened for this
claim only.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.launch import (
    LaunchPlanError,
    check_launch,
    declared_secret_names,
    plain_args,
)
from cloud_agent.mcp.models import (
    AuthKind,
    ConnectionErrorKind,
    ConnectionStatus,
    ExecutionLocation,
    Transport,
)
from cloud_agent.mcp.registry import mcp_cipher, resolve_connection
from cloud_agent_shared.sandbox_mcp import (
    ARTIFACTS_DIR,
    BROWSER_CDP_PLACEHOLDER,
    SandboxMcpServer,
)
from cloud_agent_shared.secret_redaction import MIN_SECRET_CHARS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.mcp.models import McpConnection, ThreadBinding
    from cloud_agent.mcp.registry import ResolvedConnection

logger = get_logger(__name__)

_SANDBOX_NOTE = "It drives the browser the chat and its Forks share."

#: Presets for the sandbox browser, bound to it through the placeholder the gateway fills in. Their
#: files go to the artifacts directory, which is kept out of Git.
TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "name": "playwright-sandbox",
        "label": "Playwright browser",
        "description": (
            "Open the task's own localhost app in the sandbox browser, click, fill in "
            "forms, read the page and take screenshots."
        ),
        "url": "",
        "transport": Transport.STDIO.value,
        "auth_kind": AuthKind.NONE.value,
        "location": ExecutionLocation.SANDBOX.value,
        "launch": {
            "command": "npx",
            "args": [
                "-y",
                "@playwright/mcp@0.0.83",
                "--cdp-endpoint",
                BROWSER_CDP_PLACEHOLDER,
                "--output-dir",
                f"{ARTIFACTS_DIR}/playwright-mcp",
            ],
        },
        "documentation_url": "https://github.com/microsoft/playwright-mcp",
        "notes": [_SANDBOX_NOTE],
    },
    {
        "name": "chrome-devtools-sandbox",
        "label": "Chrome DevTools",
        "description": (
            "Debug pages in the sandbox browser: console messages, network requests, "
            "performance traces and screenshots."
        ),
        "url": "",
        "transport": Transport.STDIO.value,
        "auth_kind": AuthKind.NONE.value,
        "location": ExecutionLocation.SANDBOX.value,
        "launch": {
            "command": "npx",
            "args": ["-y", "chrome-devtools-mcp@1.11.0", "--wsEndpoint", BROWSER_CDP_PLACEHOLDER],
        },
        "documentation_url": "https://github.com/ChromeDevTools/chrome-devtools-mcp",
        "notes": [_SANDBOX_NOTE],
    },
)

#: A sandbox server starts in a chat, so it is tested there.
TEST_MESSAGE = "This server starts with a chat. Its tools appear here once a chat has used it."
REFUSED_MESSAGE = (
    "This command can no longer run in a chat. Edit and save it to see what to change."
)


async def checked_in_place(store: Any, row: Mapping[str, Any]) -> tuple[bool, str]:
    """Check a sandbox connection's launch and keys as a claim does; whether it passed.

    The verdict is published, fenced to the revisions read.
    """
    resolved = await resolve_connection(store, row=row, load_snapshot=False)
    passed = sandbox_mcp_server(resolved.connection, "check") is not None
    await store.set_mcp_connection_status(
        connection_id=int(row["id"]),
        status=(ConnectionStatus.ACTIVE if passed else ConnectionStatus.ERROR).value,
        error_kind=(
            ConnectionErrorKind.NONE if passed else ConnectionErrorKind.LAUNCH_FAILED
        ).value,
        error_detail=None if passed else REFUSED_MESSAGE,
        expected_config_revision=int(row["config_revision"]),
        expected_authorization_epoch=int(row["authorization_epoch"]),
        expected_credential_version=int(row["credential_version"]),
        expected_capability_revision=int(row["capability_revision"]),
    )
    return passed, TEST_MESSAGE if passed else REFUSED_MESSAGE


def sandbox_mcp_server(connection: McpConnection, alias: str) -> SandboxMcpServer | None:
    """The host's copy of a sandbox connection, or ``None`` for another location or a refused launch."""
    if connection.config.location is not ExecutionLocation.SANDBOX:
        return None
    launch = connection.config.launch
    try:
        if launch is None:
            raise LaunchPlanError("no launch")
        # As a save writes it, so a launch saved before that still starts.
        launch = replace(launch, args=plain_args(launch.command, launch.args))
        check_launch(launch)
        return SandboxMcpServer.model_validate(
            {
                "alias": alias,
                "command": launch.command,
                "args": launch.args,
                "env": launch.env,
                "secret_env": _opened(launch.env, launch.sealed_env),
            }
        )
    except (ValueError, CredentialCipherError) as exc:
        logger.warning(
            "agent_mcp_sandbox_server_refused",
            extra={
                "event": "agent_mcp_sandbox_server_refused",
                "connection_id": connection.connection_id,
                "detail": str(exc)[:300],
            },
        )
        return None


def _opened(env: Mapping[str, str], sealed: Mapping[str, str]) -> dict[str, str]:
    names = declared_secret_names(env)
    if not names:
        return {}
    missing = [name for name in names if name not in sealed]
    if missing:
        raise LaunchPlanError(f"no stored value for {', '.join(missing)}")
    cipher = mcp_cipher()
    return {name: cipher.decrypt(sealed[name]) for name in names}


def split_bindings(
    bindings: Sequence[tuple[ResolvedConnection, ThreadBinding]],
) -> tuple[list[str], list[SandboxMcpServer]]:
    """A conversation's usable bindings: relay aliases, and sandbox servers."""
    aliases: list[str] = []
    servers: list[SandboxMcpServer] = []
    for resolved, binding in bindings:
        if not (
            binding.enabled
            and resolved.usable
            and resolved.connection.status is not ConnectionStatus.ERROR
        ):
            continue
        if resolved.connection.config.location is not ExecutionLocation.SANDBOX:
            aliases.append(binding.alias)
            continue
        server = sandbox_mcp_server(resolved.connection, binding.alias)
        if server is not None:
            servers.append(server)
    return aliases, servers


def refusal(location: ExecutionLocation, auth_kind: AuthKind | str) -> str | None:
    """Why a connection cannot be saved for the sandbox, or ``None``."""
    if location is not ExecutionLocation.SANDBOX:
        return None
    if auth_kind != AuthKind.NONE:
        return "a command takes its keys as environment values, not a sign-in"
    return None


def short_key_refusal(location: ExecutionLocation, keys: Mapping[str, str]) -> str | None:
    """Why a program's keys, about to be sealed, cannot be saved: a short one cannot be masked."""
    if location is not ExecutionLocation.SANDBOX:
        return None
    for name in sorted(keys):
        value = keys[name]
        if value and len(value.strip()) < MIN_SECRET_CHARS:
            return (
                f"Secret {name} must contain at least {MIN_SECRET_CHARS} characters; "
                "a shorter value cannot be masked in the chat's output"
            )
    return None
