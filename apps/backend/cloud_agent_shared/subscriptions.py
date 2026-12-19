"""Bring your own subscription: an agent running on its owner's own vendor sign-in.

An owner may run an agent on a subscription they hold with that agent's vendor
(a Claude plan for Claude Code, a ChatGPT plan for Codex) instead of on a model
connection. The owner signs in with the vendor's own, unmodified CLI, inside
the chat's sandbox, by running that CLI's own login command in a terminal the
platform only relays. The login the CLI stores is kept on that chat member's
own tmpfs, never in the sandbox's disk, so no checkpoint, archive, deletion
backup or Fork copy carries it out of the sandbox; it lasts while the sandbox
runs, and the owner signs in again after it stops. A turn on a subscription
starts the CLI with no platform key, no Base URL, no relay and no meter, and
the CLI reaches its vendor with the login it holds.

A deployment offers it per agent, off by default: each vendor's terms decide
whether a hosted service may (see "Bring your own subscription" in
``docs/developer/operations.md``). Where it also keeps an agent's sign-in
(``cloud_agent_shared.kept_logins``), the one file the CLI keeps its login in
is copied out at the end of a turn, stored encrypted by the control plane, and
put in the owner's next chat before its CLI starts. Never for an agent whose
vendor forbids it (``SubscriptionVendor.kept_login_file`` is ``None``);
otherwise Cloud Agent never reads, copies or forwards the login.

A turn names a subscription the way it names a connection, in
``model_connection_id``: ``sub_`` and the agent (``sub_claude-code``). It is
never a connection. No row stands behind it, and its one revision is
:data:`SUBSCRIPTION_REVISION`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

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
    tmpfs instead, one of three ways. With ``login_dir_env``, the CLI keeps
    its login in the directory that variable names; with ``login_file_env``,
    in the file that variable names (the first of ``credential_files``, in
    the member's login directory). Either way a copy found in the home is
    removed. With neither, each of ``credential_files`` in the home is a
    symbolic link into that tmpfs, which only works for a CLI that writes the
    file in place rather than renaming a new one over it. ``login_dir_flag``
    is for a CLI that keeps its login among the rest of its state, in the
    directory a flag of its own names: its launch and its sign-in are both
    given that flag with the login dir, so all of that state is on the tmpfs,
    but for ``session_dirs``. Each of those, a path in the login dir, is a
    symbolic link to the same path in the home, so the sessions kept there
    outlive the sandbox as every other agent's do. ``clear_env`` lists
    every variable that would make the CLI use something other than that
    login: a subscription launch sets none of them.

    ``status`` is empty for a CLI with no status command of its own; its live
    protocol says instead, when its session starts, that nobody is signed in.
    ``protocol`` is the platform's name for the API the CLI calls at its
    vendor: bookkeeping only, since nothing relays or translates it.
    ``cli_env`` is what every command of the CLI runs with on a subscription,
    its launch and its sign-in alike: the vendor's own lock to the sign-in, and
    whatever keeps the pinned CLI from replacing itself.

    ``model_efforts`` names, per model id, the reasoning levels the vendor
    documents for an agent that sets one apart from the model id (in the
    session's own thinking-level option), in the platform's names, weakest
    first. A model it does not name runs at Auto only: no level is read from
    an id.

    ``kept_login_file`` is the one file, relative to the member's login dir,
    that holds the CLI's login and nothing else of its state, for an agent
    whose sign-in a deployment may keep across its owner's chats
    (``cloud_agent_shared.kept_logins``). Only that file is ever kept: the
    rest of the CLI's state can name another endpoint or a command to run,
    and a chat's agent can write it. ``None`` for an agent whose vendor
    forbids a platform storing or relaying its sign-in.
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
    #: The model ids an owner is offered until their signed-in CLI lists those
    #: their plan offers (``cloud_agent_shared.subscription_models``).
    default_models: tuple[str, ...]
    protocol: str
    login_file_env: str | None = None
    cli_env: tuple[tuple[str, str], ...] = ()
    login_dir_flag: str | None = None
    session_dirs: tuple[str, ...] = ()
    model_efforts: tuple[tuple[str, tuple[str, ...]], ...] = ()
    kept_login_file: str | None = None

    def efforts(self, model: str) -> tuple[str, ...]:
        """The levels the vendor documents for ``model``; none for an id it does not name."""
        return dict(self.model_efforts).get(model, ())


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
    # provider), sends it to another host, or picks a model the plan may
    # not offer.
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
    # The CLI's own aliases, which follow the newest model of each family:
    # Opus 5.5, Fable 5.2, Sonnet 5.5 and Haiku 5.5 on Claude Code 2.1.321 or
    # later, the image's 2.1.337 included (Anthropic's model configuration
    # docs, 2026-12-06).
    default_models=("opus", "fable", "sonnet", "haiku"),
    protocol="anthropic_messages",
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
    # OpenAI's newest Codex models for a ChatGPT sign-in, in the picker order
    # of the image's Codex 0.174.0 (2026-12-06). GPT-6.2's catalog entry
    # names 0.166.0 as its minimum, and a ChatGPT sign-in no longer runs
    # the GPT-5.x models (GPT-5.5 retired on 2026-10-14; GPT-5.6 Sol and
    # Terra left the picker on 2026-12-02).
    default_models=("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra", "gpt-6-luna"),
    protocol="responses",
    # The file the link in the home points at: tokens and account id only.
    kept_login_file="auth.json",
)
GROK_SUBSCRIPTION = SubscriptionVendor(
    runtime="grok",
    agent="Grok Build",
    account="Grok",
    # Where the CLI sends a signed-in account's requests (its installer's
    # default chat proxy).
    origin="https://cli-chat-proxy.grok.com",
    # The device-code flow: the CLI prints a URL and a code, the owner enters
    # the code there, and the CLI finishes by itself.
    login=("login", "--device-auth"),
    # Grok Build has no status command: its ACP session answers session/new
    # with "Authentication required" when nobody is signed in.
    status=(),
    home_env="GROK_HOME",
    credential_files=("auth.json",),
    login_dir_env=None,
    # Grok Build reads and writes its login at the file this names, through a
    # temporary file beside it and a rename (1.0.92), so that file is put in
    # the member's login directory on tmpfs.
    login_file_env="GROK_AUTH_PATH",
    # A key, a token, a proxy, an enterprise identity provider or a login
    # helper would each be used instead of, or alongside, the owner's sign-in
    # (1.0.92's own list of credential variables included).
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
    # Grok Build's own lock: it refuses an API key, whatever its config says,
    # so only a grok.com sign-in runs it; and the image pins its release.
    cli_env=(("GROK_DISABLE_API_KEY_AUTH", "1"), ("GROK_DISABLE_AUTOUPDATER", "1")),
    # Grok Build's own models on a Grok plan, newest first (xAI's docs,
    # 2026-12-06): Grok 4.7 has been its default since 1.0.40. The CLI lists
    # the models the account's plan offers, from xAI's server.
    default_models=("grok-4.7", "grok-4.6", "grok-4.5"),
    protocol="chat_completions",
    # The file ``GROK_AUTH_PATH`` names; the rest of the home stays per chat.
    kept_login_file="auth.json",
)
MUSE_SUBSCRIPTION = SubscriptionVendor(
    runtime="muse",
    agent="Muse Code",
    account="Meta",
    # Where the CLI sends a signed-in account's requests (its Meta provider's
    # default).
    origin="https://api.meta.ai",
    # The device-code flow: the CLI prints a URL and a code, the owner approves
    # the code in their browser, and the CLI finishes by itself.
    login=("login",),
    # Muse Code has no status command (``muse auth`` only stores API keys):
    # its ACP session answers session/new with "log in to Muse before opening
    # a session" when nobody is signed in.
    status=(),
    # The chat's own Muse data home on the sandbox's disk, where its sessions
    # are kept.
    home_env="XDG_DATA_HOME",
    # Muse Code keeps all of its configuration, its login included, under
    # ``$XDG_CONFIG_HOME/muse`` (1.4.25), so that variable names the member's
    # login dir itself, and no file of the login is ever in the data home.
    credential_files=(),
    login_dir_env="XDG_CONFIG_HOME",
    # An API key, extra headers, another routing or backend lane, flags that
    # change either, another provider's key or endpoint, or the CLI's own
    # internal overrides would each be used instead of, or alongside, the
    # owner's sign-in (1.4.25's own list of variables).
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
    # Meta's newest Muse Code models (2026-12-06): Wonder on every plan,
    # Wonder Full on the Power and Maximum plans, Spark 1.3, and the small
    # Ember. The CLI takes any id and runs what the account's catalog serves.
    default_models=("muse-wonder-1.0", "muse-wonder-full-1.0", "muse-spark-1.3", "muse-ember-1.0"),
    # Bookkeeping only: Meta's API is closest to chat completions.
    protocol="chat_completions",
    # Its login alone (1.4.25's strings): never its ``settings.json``, whose
    # endpoint settings can redirect its requests or run a bearer command, nor
    # its skills.
    kept_login_file="muse/auth.json",
)

ANTIGRAVITY_SUBSCRIPTION = SubscriptionVendor(
    runtime="antigravity",
    agent="Antigravity",
    account="Google",
    # Where the CLI sends a signed-in account's requests (Google's Cloud Code
    # API, its default endpoint).
    origin="https://cloudcode-pa.googleapis.com",
    # Google's sign-in for a terminal: the CLI prints a URL, the owner signs in
    # with Google in their browser and pastes the authorization code it shows
    # back into the terminal, and the CLI exits.
    login=("acp", "--login"),
    # Antigravity has no status command: its ACP session answers session/new
    # with "Authentication required" when nobody is signed in (1.5.25).
    status=(),
    # The chat's own data home on the sandbox's disk, where its conversations
    # are kept (``session_dirs``). Antigravity itself reads no such variable.
    home_env="XDG_DATA_HOME",
    # With no keyring to reach, Antigravity keeps its login in files: its
    # OAuth token (``antigravity-cli/antigravity-oauth-token``) beside its
    # settings, auth state and conversations, in the directory its own
    # ``--gemini-dir`` names, which it writes by renaming new files over old
    # ones; and its secret store under Go's user config directory
    # (``$XDG_CONFIG_HOME/antigravity``) (1.5.25). Both name the member's
    # login dir, so the token is on tmpfs however it is written.
    credential_files=(),
    login_dir_env="XDG_CONFIG_HOME",
    login_dir_flag="--gemini-dir",
    # Its conversations, their artifacts and their implicit context: what a
    # later process of the same chat resumes from. Never its token, its
    # settings or its index of conversations, which stay on tmpfs.
    session_dirs=(
        "antigravity-cli/conversations",
        "antigravity-cli/brain",
        "antigravity-cli/implicit",
    ),
    # An API key or token, Application Default Credentials or a service
    # account, another Google project, endpoint, account or sign-in mode, a
    # gateway, proxy or CA, an already running language server, or a keyring
    # would each be used instead of, or alongside, the owner's sign-in; and
    # another state directory could keep the login off the tmpfs (1.5.25's
    # own variables, read from its binary).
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
    # The release is pinned here: Antigravity must not replace itself.
    cli_env=(("AGY_CLI_DISABLE_AUTO_UPDATE", "true"),),
    # Antigravity's newest models, by their own ids, without a thinking level
    # (Google's model docs, 2026-12-06): Gemini 4 Neon and Carbon on Google AI
    # Pro and Ultra, and Hydrogen on every plan. Its ACP session offers the
    # model and the thinking level as two options, and Claude models only to
    # the IDEs Google names (its ACP guide), so none is listed here.
    default_models=("gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"),
    # The thinking levels Google documents for each (its model docs,
    # 2026-12-06): Low, Medium (its default) and High, and Extra (``xhigh``,
    # as its CLI names it) on Neon and Hydrogen.
    model_efforts=(
        ("gemini-4-neon", ("low", "medium", "high", "xhigh")),
        ("gemini-4-carbon", ("low", "medium", "high")),
        ("gemini-4-hydrogen", ("low", "medium", "high", "xhigh")),
    ),
    # Bookkeeping only: Google's API is closest to chat completions.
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
    "ANTIGRAVITY_SUBSCRIPTION",
    "CLAUDE_SUBSCRIPTION",
    "CODEX_SUBSCRIPTION",
    "GROK_SUBSCRIPTION",
    "MUSE_SUBSCRIPTION",
    "SIGN_IN_REQUIRED",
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
