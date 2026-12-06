"""Subscription sign-in: an agent running on its owner's own vendor sign-in.

An owner may run an agent on a subscription they hold with that agent's vendor
(a Claude plan for Claude Code, a ChatGPT plan for Codex) instead of on a model
connection. The owner signs in with the vendor's own, unmodified CLI, inside
the chat's sandbox, by running that CLI's own login command in a terminal the
platform only relays. The login the CLI stores is kept on that chat member's
own tmpfs, never in the sandbox's disk, so no checkpoint, archive, deletion
backup or Fork copy carries it out of the sandbox; it lasts while the sandbox
runs, and the owner signs in again after it stops. Cloud Agent never reads,
copies or forwards it: a turn on a subscription starts the CLI with no
platform key, no Base URL, no relay and no meter, and the CLI reaches its
vendor with the login it holds.

A deployment offers it per agent, off by default: each vendor's terms decide
whether a hosted service may (see "Subscription sign-in" in
``docs/developer/operations.md``).

A turn names a subscription the way it names a connection, in
``model_connection_id``: ``sub_`` and the agent (``sub_claude-code``). It is
never a connection. No row stands behind it, and its one revision is
:data:`SUBSCRIPTION_REVISION`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: A host advertises this when its runner and sandbox manager can launch a
#: member on its owner's own vendor sign-in: no key, the vendor's own endpoint,
#: and the member's sign-in checked before the CLI starts. A host without it
#: gets such a claim back.
SUBSCRIPTION_CAPABILITY = "subscription-sign-in-v1"

#: What a turn's ``model_connection_id`` holds when it runs on a subscription.
SUBSCRIPTION_PREFIX = "sub_"
SUBSCRIPTION_SOURCE_ID = re.compile(r"sub_[a-z][a-z0-9-]{0,31}")
#: A subscription has no credential revision: what it runs on is in the
#: member's own home, which the control plane never sees change.
SUBSCRIPTION_REVISION = 1
#: Why a turn on a subscription could not start: its member is not signed in.
#: The host ends the turn with it, and the web app offers sign-in.
SIGN_IN_REQUIRED = "subscription_sign_in_required"


@dataclass(frozen=True)
class SubscriptionVendor:
    """How one agent's CLI signs in to its vendor, and where it keeps the login.

    ``login`` and ``status`` follow the CLI's binary. ``home_env`` is the
    variable the platform already points at the member's private provider
    home: on the sandbox's disk, so everything in it can leave the sandbox in
    a checkpoint. The login (``credential_files``) is kept on the member's
    tmpfs instead, one of two ways. With ``login_dir_env``, the CLI keeps its
    login in the directory that variable names, and a copy found in the home
    is removed. Without it, each of ``credential_files`` in the home is a
    symbolic link into that tmpfs, which only works for a CLI that writes the
    file in place rather than renaming a new one over it. ``clear_env`` lists
    every variable that would make the CLI use something other than that
    login: a subscription launch sets none of them.
    """

    runtime: str
    #: The agent, and the account the owner signs in with, as people name them.
    agent: str
    account: str
    #: Where the CLI sends its requests on a sign-in; never configured.
    origin: str
    login: tuple[str, ...]
    status: tuple[str, ...]
    home_env: str
    credential_files: tuple[str, ...]
    login_dir_env: str | None
    clear_env: tuple[str, ...]
    #: The model ids a deployment offers until its administrator lists others.
    default_models: tuple[str, ...]


CLAUDE_SUBSCRIPTION = SubscriptionVendor(
    runtime="claude-code",
    agent="Claude Code",
    account="Claude",
    origin="https://api.anthropic.com",
    # The pasted-code flow: the CLI prints a URL, the owner signs in at
    # claude.ai and pastes the code it shows back into the same terminal.
    login=("auth", "login", "--claudeai"),
    status=("auth", "status"),
    home_env="CLAUDE_CONFIG_DIR",
    credential_files=(".credentials.json",),
    # Claude Code writes its login to a new file it renames over the old one,
    # so a link would be replaced; it reads this variable before
    # CLAUDE_CONFIG_DIR to choose where the login lives (2.1.220).
    login_dir_env="CLAUDE_SECURESTORAGE_CONFIG_DIR",
    # Anything here outranks the stored login (an API key, a token, a cloud
    # provider) or sends it to another host.
    clear_env=(
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_SMALL_FAST_MODEL",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_SUBAGENT_MODEL",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
    ),
    # The CLI's own aliases, which follow the newest model of each family.
    default_models=("opus", "sonnet", "haiku"),
)
CODEX_SUBSCRIPTION = SubscriptionVendor(
    runtime="codex",
    agent="Codex",
    account="ChatGPT",
    origin="https://chatgpt.com",
    # The device-code flow: the CLI prints a URL and a one-time code, the
    # owner enters the code at that URL, and the CLI finishes by itself.
    login=("login", "--device-auth"),
    status=("login", "status"),
    home_env="CODEX_HOME",
    credential_files=("auth.json",),
    # Codex opens auth.json in place to write it (0.145.0), so a link into the
    # member's tmpfs keeps the login there.
    login_dir_env=None,
    clear_env=("CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
    # The models 0.145.0 lists in its picker.
    default_models=("gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-5.5"),
)

#: Every agent whose CLI can run on its vendor's own sign-in, by runtime id.
SUBSCRIPTION_VENDORS: dict[str, SubscriptionVendor] = {
    vendor.runtime: vendor for vendor in (CLAUDE_SUBSCRIPTION, CODEX_SUBSCRIPTION)
}


def subscription_source_id(runtime: str) -> str:
    """The source id a turn on ``runtime``'s subscription names."""
    return f"{SUBSCRIPTION_PREFIX}{runtime}"


def is_subscription_source(value: object) -> bool:
    """Whether ``value`` has the shape of a subscription source id."""
    return isinstance(value, str) and SUBSCRIPTION_SOURCE_ID.fullmatch(value) is not None


def subscription_runtime(value: object) -> str | None:
    """The runtime a subscription source id names, or ``None`` for anything else.

    Only a runtime that has a vendor here: ``sub_opencode`` has the shape and
    names nothing.
    """
    if not is_subscription_source(value):
        return None
    runtime = str(value).removeprefix(SUBSCRIPTION_PREFIX)
    return runtime if runtime in SUBSCRIPTION_VENDORS else None


def subscription_vendor(runtime: str) -> SubscriptionVendor | None:
    """The vendor ``runtime``'s CLI signs in to, or ``None`` when it has none."""
    return SUBSCRIPTION_VENDORS.get(runtime)


__all__ = [
    "CLAUDE_SUBSCRIPTION",
    "CODEX_SUBSCRIPTION",
    "SIGN_IN_REQUIRED",
    "SUBSCRIPTION_CAPABILITY",
    "SUBSCRIPTION_PREFIX",
    "SUBSCRIPTION_REVISION",
    "SUBSCRIPTION_SOURCE_ID",
    "SUBSCRIPTION_VENDORS",
    "SubscriptionVendor",
    "is_subscription_source",
    "subscription_runtime",
    "subscription_source_id",
    "subscription_vendor",
]
