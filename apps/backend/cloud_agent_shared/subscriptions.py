"""Bring your own subscription: an agent running on its owner's own vendor sign-in.

The owner signs in with the vendor's own, unmodified CLI in a terminal the
platform only relays. The login stays on the member's tmpfs, so no checkpoint,
archive, backup or Fork copy carries it out of the sandbox, and only the one
file of an agent whose vendor allows it is ever kept
(``cloud_agent_shared.kept_logins``). A turn on a subscription starts the CLI
with no platform key, Base URL, relay or meter.

A turn names a subscription in ``model_connection_id`` as ``sub_`` and the
agent (``sub_claude-code``); no connection row stands behind it. See "Bring
your own subscription" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SUBSCRIPTION_PREFIX = "sub_"
SUBSCRIPTION_SOURCE_ID = re.compile(r"sub_[a-z][a-z0-9-]{0,31}")
#: Fixed: the control plane never sees the login change.
SUBSCRIPTION_REVISION = 1
#: Why a turn could not start: its member is not signed in. The web app then offers sign-in.
SIGN_IN_REQUIRED = "subscription_sign_in_required"
#: The ``lifecycle`` phases of a turn that waits for its owner to sign in, and that goes on.
SIGN_IN_WAITING = "subscription_sign_in_waiting"
SIGNED_IN = "subscription_signed_in"


@dataclass(frozen=True)
class SubscriptionVendor:
    """How one agent's CLI signs in to its vendor, and where it keeps the login."""

    runtime: str
    #: The account the owner signs in with, and the agent, as people name them.
    agent: str
    account: str
    #: Where the CLI sends its requests on a sign-in; never configured.
    origin: str
    #: Arguments after the CLI's binary; no ``status`` when it has no such command.
    login: tuple[str, ...]
    status: tuple[str, ...]
    #: Names the member's provider home, whose contents can leave the sandbox in a checkpoint.
    home_env: str
    #: Login files kept on the member's tmpfs instead. Without ``login_dir_env``
    #: or ``login_file_env``, each is a link from the home into it, which holds
    #: only for a CLI that writes where the link leads.
    credential_files: tuple[str, ...]
    #: Names the directory the CLI keeps its login in.
    login_dir_env: str | None
    #: Every variable that would make the CLI use something other than the login.
    clear_env: tuple[str, ...]
    #: Offered until the owner's signed-in CLI lists those their plan has.
    default_models: tuple[str, ...]
    #: The API the CLI calls at its vendor: bookkeeping, since nothing relays it.
    protocol: str
    #: Names the file the CLI keeps its login in, the first of ``credential_files``.
    login_file_env: str | None = None
    #: Set for every command of the CLI on a subscription, its sign-in included.
    cli_env: tuple[tuple[str, str], ...] = ()
    #: Names the directory of all the CLI's state, for one that mixes its login into it.
    login_dir_flag: str | None = None
    #: Paths in that directory linked into the home, so sessions outlive the sandbox.
    session_dirs: tuple[str, ...] = ()
    #: Reasoning levels the vendor documents per model id, weakest first.
    model_efforts: tuple[tuple[str, tuple[str, ...]], ...] = ()
    #: The one file, relative to the login dir, that may be kept across the
    #: owner's chats; ``None`` where the vendor forbids a platform storing it.
    #: Never more: the rest of the CLI's state can name an endpoint or a command.
    kept_login_file: str | None = None
    #: Its login command first signs out of the login it finds, and revokes it at the vendor: it
    #: runs in an empty home, and the new login file takes the old one's place once it succeeds.
    login_signs_out: bool = False
    #: A running CLI reads a new login file by itself; any other uses the one it started with.
    rereads_login: bool = False

    def efforts(self, model: str) -> tuple[str, ...]:
        """The levels the vendor documents for ``model``; none for an id it does not name."""
        return dict(self.model_efforts).get(model, ())


CLAUDE_SUBSCRIPTION = SubscriptionVendor(
    runtime="claude-code",
    agent="Claude Code",
    account="Claude",
    origin="https://api.anthropic.com",
    # The CLI prints a URL; the owner pastes back the code claude.ai shows.
    login=("auth", "login", "--claudeai"),
    status=("auth", "status"),
    home_env="CLAUDE_CONFIG_DIR",
    credential_files=(".credentials.json",),
    # Claude Code renames a new login file over the old one, which would replace a link (2.1.220).
    login_dir_env="CLAUDE_SECURESTORAGE_CONFIG_DIR",
    # Anything here outranks the stored login, sends it to another host, or picks a model the plan
    # may not offer.
    clear_env=(
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_SMALL_FAST_MODEL",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_SUBAGENT_MODEL",
        "CLAUDE_CODE_SUBAGENT_MODEL_FORCE",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
    ),
    # The CLI's own aliases for the newest model of each family.
    default_models=("opus", "fable", "sonnet", "haiku"),
    # Before each request (2.1.337).
    rereads_login=True,
    protocol="anthropic_messages",
)
CODEX_SUBSCRIPTION = SubscriptionVendor(
    runtime="codex",
    agent="Codex",
    account="ChatGPT",
    origin="https://chatgpt.com",
    # The CLI prints a URL and a one-time code, and finishes by itself.
    login=("login", "--device-auth"),
    status=("login", "status"),
    home_env="CODEX_HOME",
    credential_files=("auth.json",),
    # A refresh replaces the file the link leads to, so the link into the member's tmpfs holds.
    # ``codex login`` first deletes the link, and revokes the login behind it (0.174.0, 0.180.0).
    login_dir_env=None,
    login_signs_out=True,
    clear_env=("CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
    # A ChatGPT sign-in's newest Codex models, in the picker order of Codex 0.174.0 (2026-12-06).
    default_models=("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra", "gpt-6-luna"),
    protocol="responses",
    kept_login_file="auth.json",
)
GROK_SUBSCRIPTION = SubscriptionVendor(
    runtime="grok",
    agent="Grok Build",
    account="Grok",
    # Its installer's default chat proxy.
    origin="https://cli-chat-proxy.grok.com",
    login=("login", "--device-auth"),
    # Its ACP session answers session/new with "Authentication required" when nobody is signed in.
    status=(),
    home_env="GROK_HOME",
    credential_files=("auth.json",),
    login_dir_env=None,
    # It renames a new login file over the one this names (1.0.92).
    login_file_env="GROK_AUTH_PATH",
    # Each would be used instead of, or alongside, the owner's sign-in (1.0.92's own list).
    clear_env=(
        "XAI_API_KEY",
        "GROK_AUTH",
        "GROK_CODE_XAI_API_KEY",
        "GROK_EXTRA_AUTH_KEY",
        "GROK_CLI_CHAT_PROXY_BASE_URL",
        "GROK_PROXY_URL",
        "GROK_DEPLOYMENT_KEY",
        "GROK_OIDC_ISSUER",
        "GROK_OIDC_CLIENT_ID",
        "GROK_AUTH_PROVIDER_COMMAND",
    ),
    # Grok Build refuses an API key under this lock, whatever its config says.
    cli_env=(("GROK_DISABLE_API_KEY_AUTH", "1"), ("GROK_DISABLE_AUTOUPDATER", "1")),
    # Newest first (xAI's docs, 2026-12-06).
    default_models=("grok-4.7", "grok-4.6", "grok-4.5"),
    protocol="chat_completions",
    kept_login_file="auth.json",
)
MUSE_SUBSCRIPTION = SubscriptionVendor(
    runtime="muse",
    agent="Muse Code",
    account="Meta",
    # Its Meta provider's default.
    origin="https://api.meta.ai",
    login=("login",),
    # ``muse auth`` only stores API keys; its ACP session says when nobody is signed in.
    status=(),
    home_env="XDG_DATA_HOME",
    # Its whole configuration, login included, is under ``$XDG_CONFIG_HOME/muse`` (1.4.25), so that
    # variable names the login dir and nothing is linked.
    credential_files=(),
    login_dir_env="XDG_CONFIG_HOME",
    # Each would be used instead of, or alongside, the owner's sign-in (1.4.25's own list).
    clear_env=(
        "META_API_KEY",
        "MUSE_CUSTOM_HEADERS",
        "MUSE_WWW_ROUTING",
        "MUSE_LANE_BACKEND",
        "MUSE_FLAGS",
        "MUSE_MODEL",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENROUTER_API_KEY",
        "OPENROUTER_BASE_URL",
        "TBH_MODEL",
        "TBH_EVAL_APPEND_SYSTEM_PROMPT",
        "TBH_EVAL_APPEND_SYSTEM_PROMPT_FILE",
        "TBH_EVAL_APPEND_DEVELOPER_PROMPT_FILE",
    ),
    # Meta's newest Muse Code models (2026-12-06).
    default_models=("muse-wonder-1.0", "muse-wonder-full-1.0", "muse-spark-1.3", "muse-ember-1.0"),
    # Closest to Meta's own API.
    protocol="chat_completions",
    # Never its ``settings.json``, which can redirect its requests or run a bearer command.
    kept_login_file="muse/auth.json",
)

ANTIGRAVITY_SUBSCRIPTION = SubscriptionVendor(
    runtime="antigravity",
    agent="Antigravity",
    account="Google",
    # Google's Cloud Code API, its default endpoint.
    origin="https://cloudcode-pa.googleapis.com",
    # The CLI prints a URL; the owner pastes back the authorization code Google shows.
    login=("acp", "--login"),
    # Its ACP session says when nobody is signed in (1.5.25).
    status=(),
    # Only where ``session_dirs`` point; Antigravity reads no such variable.
    home_env="XDG_DATA_HOME",
    # With no keyring, its token is in the ``--gemini-dir`` directory and its secret store under
    # ``$XDG_CONFIG_HOME/antigravity`` (1.5.25); both name the login dir.
    credential_files=(),
    login_dir_env="XDG_CONFIG_HOME",
    login_dir_flag="--gemini-dir",
    # What a later process of the chat resumes from; never its token, settings or index.
    session_dirs=(
        "antigravity-cli/conversations",
        "antigravity-cli/brain",
        "antigravity-cli/implicit",
    ),
    # Each would be used instead of, or alongside, the owner's sign-in, or could move the login off
    # the tmpfs (1.5.25's own variables, read from its binary).
    clear_env=(
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_LOCATION",
        "GOOGLE_CLOUD_QUOTA_PROJECT",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "GOOGLE_GENAI_USE_ENTERPRISE",
        "GOOGLE_GEMINI_BASE_URL",
        "GOOGLE_SERVICE_ACCOUNT_AUTH",
        "GEMINI_DEFAULT_PROJECT",
        "ANTIGRAVITY_PROJECT_ID",
        "CLOUD_CODE_URL",
        "JETSKI_SERVICE_ENDPOINT_URL",
        "JETSKI_PROXY_SOCKET",
        "JETSKI_OAUTH_TOKEN",
        "AGY_CLI_TOKEN_SEEDED",
        "AGY_CLI_FORCE_FILE_TOKEN_STORAGE",
        "ANTIGRAVITY_CREDENTIAL_SCOPE",
        "AGY_ADC_AUTH",
        "AGY_ACCOUNT",
        "AGY_BUSINESS_PAYGO_TIER",
        "AGY_CDE_ENTERPRISE_AUTH",
        "AGY_CDE_SEAMLESS_AUTH",
        "AGY_CLI_CDE_AUTH_ACTION",
        "AGY_ACP_ENABLE_GATEWAY_AUTH",
        "AGY_LLM_GATEWAY_URL",
        "AGY_LLM_GATEWAY_API_KEY",
        "AGY_LLM_GATEWAY_HEADERS",
        "AGY_LLM_GATEWAY_PROXY_URL",
        "AGY_LLM_GATEWAY_CA_CERT",
        "AGY_LLM_GATEWAY_CLIENT_CERT",
        "AGY_LLM_GATEWAY_CLIENT_KEY",
        "AGY_LLM_GATEWAY_WIRE_PROTOCOL",
        "AGY_LLM_GATEWAY_MODELS",
        "AGY_LLM_GATEWAY_EXTRA_MODELS",
        "AGY_LLM_GATEWAY_TIER_PRO",
        "AGY_LLM_GATEWAY_TIER_FLASH",
        "AGY_LLM_GATEWAY_TIER_FLASH_LITE",
        "AGY_CA_CERT",
        "AGY_PROXY_STRICT_SSL",
        "ANTIGRAVITY_GEMINI_DIR",
        "ANTIGRAVITY_APP_DATA_DIR",
        "JETSKI_APP_DATA_DIR",
        "ANTIGRAVITY_CONFIG_REL_DIR",
        "ANTIGRAVITY_LS_ADDRESS",
        "ANTIGRAVITY_CSRF_TOKEN",
        "DBUS_SESSION_BUS_ADDRESS",
    ),
    cli_env=(("AGY_CLI_DISABLE_AUTO_UPDATE", "true"),),
    # Google's model docs, 2026-12-06. Its ACP session offers Claude models only to the IDEs Google
    # names, so none is listed.
    default_models=("gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"),
    # The levels Google documents for each (2026-12-06).
    model_efforts=(
        ("gemini-4-neon", ("low", "medium", "high", "xhigh")),
        ("gemini-4-carbon", ("low", "medium", "high")),
        ("gemini-4-hydrogen", ("low", "medium", "high", "xhigh")),
    ),
    # Closest to Google's own API.
    protocol="chat_completions",
)

#: Every agent whose CLI can run on its vendor's own sign-in, by runtime id.
SUBSCRIPTION_VENDORS: dict[str, SubscriptionVendor] = {
    vendor.runtime: vendor
    for vendor in (
        CLAUDE_SUBSCRIPTION,
        CODEX_SUBSCRIPTION,
        GROK_SUBSCRIPTION,
        MUSE_SUBSCRIPTION,
        ANTIGRAVITY_SUBSCRIPTION,
    )
}


def subscription_source_id(runtime: str) -> str:
    """The source id a turn on ``runtime``'s subscription names."""
    return f"{SUBSCRIPTION_PREFIX}{runtime}"


def is_subscription_source(value: object) -> bool:
    """Whether ``value`` has the shape of a subscription source id."""
    return isinstance(value, str) and SUBSCRIPTION_SOURCE_ID.fullmatch(value) is not None


def subscription_runtime(value: object) -> str | None:
    """The runtime a subscription source id names, or ``None`` for anything else."""
    if not is_subscription_source(value):
        return None
    runtime = str(value).removeprefix(SUBSCRIPTION_PREFIX)
    return runtime if runtime in SUBSCRIPTION_VENDORS else None


def subscription_vendor(runtime: str) -> SubscriptionVendor | None:
    """The vendor ``runtime``'s CLI signs in to, or ``None`` when it has none."""
    return SUBSCRIPTION_VENDORS.get(runtime)
