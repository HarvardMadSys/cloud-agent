"""MCP servers that run inside the task sandbox: what crosses from admission to the host.

The control plane sends a launch already checked against the sandbox launch
policy, and the host admits it to the sandbox's MCP gateway for that member. A
server's own keys are ``secret://NAME`` entries of ``env``, with their values in
``secret_env``, and never in ``args``, which every process of the sandbox can read;
``${NAME}`` in ``args`` or ``env`` is filled on the host from the chat's environment.
Neither value goes into the gateway's admission, which every slot can read; only the
slot's runner gets them.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent_shared.secret_redaction import MASKED, MIN_SECRET_CHARS

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The gateway's fixed loopback address.
SANDBOX_MCP_URL = "http://127.0.0.1:47801/mcp"
SANDBOX_MCP_SERVER_NAME = "sandbox"
#: How long a CLI waits for the gateway's tool list. Longer than the gateway itself waits for a
#: server (``INSTALL_WAIT_S`` in ``cloud-agent-mcp``): a CLI that gives up has none of the tools.
SANDBOX_TOOLS_LIMIT_S = 180
#: The package runners a sandbox server may start with. The gateway refuses
#: anything else whatever it is sent.
SANDBOX_MCP_COMMANDS = ("npx", "uvx")
#: Replaced, when the server starts, with the sandbox browser's CDP URL.
BROWSER_CDP_PLACEHOLDER = "${CLOUD_AGENT_BROWSER_CDP}"
#: Kept out of Git, shown in the workspace files
#: (``CLOUD_AGENT_ARTIFACTS_DIR``).
ARTIFACTS_DIR = "/workspace/.cloud-agent-artifacts"
MAX_SANDBOX_MCP_SERVERS = 16
MAX_SANDBOX_MCP_ARGS = 64
MAX_SANDBOX_MCP_ENV = 64
#: In characters, of one ``env`` value as the launch writes it; a key's own value is sealed beside.
MAX_SANDBOX_MCP_ENV_VALUE = 4096
#: As ``cloud_agent.mcp.models.ALIAS_PATTERN``.
ALIAS_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$"
ENV_NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]{0,127}$"
#: Names a server's ``env`` cannot set: the program's surroundings, which the gateway sets, and
#: the runner settings that would install or start anything but the pinned package. npm reads
#: its settings in any case. The gateway holds a copy.
RESERVED_ENV_PATTERN = (
    r"^(?:PATH|HOME|LD_.*|(?i:npm_config_(?:call|package|prefix))"
    r"|UV_(?:CONFIG_FILE|ENV_FILE|FIND_LINKS|OVERRIDE))$"
)
SECRET_PREFIX = "secret://"
#: npm's options for the credential of one registry, ``--//<host>/:_authToken=<value>``. The gateway
#: holds a copy, and gives npm each as an environment value, so they may take a key.
NPM_CREDENTIAL_PATTERN = r"--(//[^=\s]+:(?:_authToken|_auth|_password|username))=(.+)"
#: Filled from the chat's environment where the server starts.
ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]{0,127})\}")
MAX_SECRET_BYTES = 32768


def environment_references(values: object) -> set[str]:
    """The ``${NAME}`` names a server's arguments and environment refer to."""
    texts = values if isinstance(values, (list, tuple)) else [values]
    names: set[str] = set()
    for text in texts:
        if isinstance(text, str):
            names.update(ENV_REFERENCE.findall(text))
    names.discard(BROWSER_CDP_PLACEHOLDER[2:-1])
    return names


class SandboxMcpServer(BaseModel):
    """One admitted sandbox server, as a claim carries it to the host."""

    # An error's text would otherwise quote the input, which holds the keys.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    alias: str = Field(pattern=ALIAS_PATTERN)
    command: Literal["npx", "uvx"]
    args: tuple[str, ...] = Field(default=(), max_length=MAX_SANDBOX_MCP_ARGS)
    env: dict[str, str] = Field(default_factory=dict, max_length=MAX_SANDBOX_MCP_ENV)
    #: The values of ``env``'s ``secret://NAME`` entries, never in the gateway's
    #: admission.
    secret_env: Annotated[dict[str, str], MASKED] = Field(
        default_factory=dict, max_length=MAX_SANDBOX_MCP_ENV, repr=False
    )

    @field_validator("alias")
    @classmethod
    def _no_separator(cls, value: str) -> str:
        if "__" in value:
            raise ValueError("a sandbox MCP alias cannot contain '__'")
        return value

    @field_validator("args")
    @classmethod
    def _bounded_args(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if sum(len(arg) for arg in value) > 8192 or any("\0" in arg for arg in value):
            raise ValueError("sandbox MCP arguments are too long or contain NUL")
        return value

    @field_validator("env")
    @classmethod
    def _env_names(cls, value: dict[str, str]) -> dict[str, str]:
        for name, item in value.items():
            if not re.fullmatch(ENV_NAME_PATTERN, name):
                raise ValueError(f"{name!r} is not an environment variable name")
            if "\0" in item or len(item) > MAX_SANDBOX_MCP_ENV_VALUE:
                raise ValueError(f"{name}: an environment value is too long or contains NUL")
        return value

    @model_validator(mode="after")
    def _every_secret_has_its_value(self) -> SandboxMcpServer:
        named = {
            item.removeprefix(SECRET_PREFIX)
            for item in self.env.values()
            if item.startswith(SECRET_PREFIX)
        }
        if set(self.secret_env) != named:
            raise ValueError(f"{self.alias}: secret values do not match its secret:// entries")
        for name, item in self.secret_env.items():
            if "\0" in item or len(item.encode()) > MAX_SECRET_BYTES:
                raise ValueError(f"{self.alias}: the value of {name} is too long or contains NUL")
        return self

    def admission(self) -> dict[str, object]:
        """What the gateway's admission names this server with: no secret value."""
        return {
            "alias": self.alias,
            "command": self.command,
            "args": list(self.args),
            "env": dict(sorted(self.env.items())),
        }

    def secrets(self) -> dict[str, str]:
        """This server's own keys by name, for the output redactor.

        A shorter one than ``MIN_SECRET_CHARS`` is left out: masking ``"1"``
        would blank every 1 in the output. Saving refuses such a key.
        """
        return {
            f"sandbox-mcp:{self.alias}:{name}": value
            for name, value in self.secret_env.items()
            if len(value.strip()) >= MIN_SECRET_CHARS
        }

    def runner_secrets(self, environment: Mapping[str, str]) -> dict[str, str]:
        """The values only the slot's runner gets: its keys, and referenced environment."""
        referenced = environment_references([*self.args, *self.env.values()])
        values = {name: environment[name] for name in sorted(referenced) if name in environment}
        return {**values, **self.secret_env}


def parse_sandbox_mcp_servers(raw: object) -> tuple[SandboxMcpServer, ...]:
    """The servers a claim names, validated."""
    if not isinstance(raw, list) or len(raw) > MAX_SANDBOX_MCP_SERVERS:
        raise ValueError(f"sandbox_mcp_servers must be a list of at most {MAX_SANDBOX_MCP_SERVERS}")
    servers = tuple(SandboxMcpServer.model_validate(item) for item in raw)
    if len({server.alias for server in servers}) != len(servers):
        raise ValueError("sandbox MCP aliases must be distinct")
    return servers
