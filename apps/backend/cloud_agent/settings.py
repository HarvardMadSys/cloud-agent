"""Validated, database-backed application settings shared by both listeners.

The environment is imported once, when the settings row is first created, and the service keys it
lacks are generated then (:data:`GENERATED_ON_FIRST_START`). After that the database is
authoritative. Secrets are encrypted under a separate domain and never returned to the browser.
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import threading
from typing import TYPE_CHECKING, Any

from cloud_agent.accounts.settings_registry import ACCOUNT_SETTINGS
from cloud_agent.crypto.credential_cipher import CredentialCipher, CredentialCipherError
from cloud_agent.crypto.domain_cipher import settings_root_key
from cloud_agent.domain.audited_changes import audited_changes
from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.domain.model_sign_in import MODEL_SIGN_IN_SETTINGS
from cloud_agent.domain.sign_in_provider import SIGN_IN_PROVIDER_SETTINGS
from cloud_agent.domain.subscriptions import SUBSCRIPTION_SETTINGS
from cloud_agent.logging_utils import apply_logging_settings, get_logger
from cloud_agent.setting_definition import (
    MINIMUM_CREDENTIAL_BYTES as MINIMUM_CREDENTIAL_BYTES,
    InvalidSetting as InvalidSetting,
    RefusedSettingKept,
    Setting,
    SettingsRevisionConflict as SettingsRevisionConflict,
    SettingTooShort,
    SettingValue,
    _github_api_url,
    _github_install_url,
    _gitlab_redirect_uri,
    _package_registry_url,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from cloud_agent.ports.settings import SettingsRepository


class SettingsEncryptionError(Exception):
    """Persisted settings cannot be encrypted or decrypted safely."""


#: The operator's alert webhook, which the settings API checks before saving it.
ALERT_WEBHOOK_SETTING = "alert_webhook_url"

#: Extensions, publishers or ``*``, separated by commas.
_VSCODE_EXTENSION = r"\s*(?:\*|[a-zA-Z0-9][\w-]*(?:\.[a-zA-Z0-9][\w-]*)?)\s*"
_VSCODE_EXTENSIONS = re.compile(rf"\s*|{_VSCODE_EXTENSION}(?:,{_VSCODE_EXTENSION})*", re.ASCII)

#: Each was tried in the browser. The web app's ``extensions.ts`` says which needs no install.
DEFAULT_VSCODE_EXTENSIONS = (
    "esbenp.prettier-vscode, redhat.vscode-yaml, vscodevim.vim, "
    "dracula-theme.theme-dracula, PKief.material-icon-theme"
)

#: What the application is called when ``site.app_name`` is empty.
DEFAULT_APPLICATION_NAME = "Cloud Agent"


SETTINGS: tuple[Setting, ...] = (
    Setting(
        "log_level",
        "Control-plane log level",
        "Operations",
        "INFO",
        env="AGENT_LOG_LEVEL",
        choices=("NOTSET", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        description="Applies to logging owned by the control plane after settings synchronize. Host process logs remain deployment configuration.",
    ),
    Setting(
        "log_format",
        "Control-plane log format",
        "Operations",
        "text",
        env="AGENT_LOG_FORMAT",
        choices=("text", "json"),
        description="Text or structured JSON output. Applies to the control plane's own log handler without a restart.",
    ),
    # Also the Retry-After a caller refused in the meantime is given.
    Setting(
        "github_reload_interval_s",
        "GitHub configuration retry interval (seconds)",
        "Source control",
        30.0,
        1,
        3600,
    ),
    # Bounds how long a revoked permission still reads as granted.
    Setting(
        "github_repository_cache_s",
        "GitHub repository cache duration (seconds)",
        "Source control",
        60.0,
        1,
        3600,
    ),
    Setting(
        "github_request_timeout_s",
        "GitHub request timeout (seconds)",
        "Source control",
        30.0,
        0.1,
        300,
    ),
    Setting(
        "gitlab_request_timeout_s",
        "GitLab request timeout (seconds)",
        "Source control",
        20.0,
        0.1,
        300,
    ),
    Setting(
        "mcp_registry_url",
        "MCP registry URL",
        "MCP",
        "https://registry.modelcontextprotocol.io",
        url=True,
        https_only=True,
    ),
    Setting(
        "mcp_catalog_sync_seconds",
        "MCP catalog refresh interval (seconds)",
        "MCP",
        3600.0,
        1,
        86400,
    ),
    Setting(
        "mcp_catalog_retry_seconds", "MCP catalog retry interval (seconds)", "MCP", 300.0, 1, 3600
    ),
    Setting(
        "mcp_catalog_sync_timeout_s",
        "MCP catalog refresh timeout (seconds)",
        "MCP",
        240.0,
        0.1,
        600,
    ),
    Setting(
        "mcp_catalog_request_timeout_s",
        "MCP catalog request timeout (seconds)",
        "MCP",
        15.0,
        0.1,
        300,
    ),
    Setting(
        "mcp_catalog_storage_timeout_s",
        "MCP catalog storage timeout (seconds)",
        "MCP",
        10.0,
        0.1,
        300,
    ),
    Setting("mcp_request_timeout_s", "MCP request timeout (seconds)", "MCP", 120.0, 0.1, 300),
    Setting("mcp_connect_timeout_s", "MCP connection timeout (seconds)", "MCP", 10.0, 0.1, 300),
    Setting("mcp_metadata_timeout_s", "MCP metadata timeout (seconds)", "MCP", 20.0, 0.1, 300),
    Setting(
        "web_search_provider",
        "Web search provider",
        "Web search",
        "auto",
        env="WEB_SEARCH_PROVIDER",
        choices=("auto", "serper", "brave", "parallel"),
        description=(
            "The search service behind the built-in web search tool. Auto picks Serper, then "
            "Brave, then Parallel, among those with a key."
        ),
        guide="configuration.md#web-search",
    ),
    Setting(
        "serper_api_key",
        "Serper API key",
        "Web search",
        "",
        env="SERPER_API_KEY",
        secret=True,
        description=(
            "Enables Serper.dev for web search. The key stays in the control plane and never "
            "enters a sandbox."
        ),
        guide="configuration.md#web-search",
    ),
    Setting(
        "brave_search_api_key",
        "Brave Search API key",
        "Web search",
        "",
        env="BRAVE_SEARCH_API_KEY",
        secret=True,
        description=(
            "Enables Brave Search for web search. Review Brave's retention and end-user terms "
            "before adding a key."
        ),
        guide="configuration.md#web-search",
    ),
    Setting(
        "parallel_api_key",
        "Parallel API key",
        "Web search",
        "",
        env="PARALLEL_API_KEY",
        secret=True,
        description=(
            "Enables Parallel Search for web search. Review Parallel's data-use, retention and "
            "end-user terms before adding a key."
        ),
        guide="configuration.md#web-search",
    ),
    Setting(
        "site.app_name",
        "Application name",
        "Appearance",
        DEFAULT_APPLICATION_NAME,
        env="AGENT_WEB_APP_NAME",
    ),
    Setting("site.org_name", "Organization name", "Appearance", "", env="AGENT_WEB_ORG_NAME"),
    Setting(
        "site.org_url", "Organization URL", "Appearance", "", env="AGENT_WEB_ORG_URL", url=True
    ),
    Setting(
        "site.status_url", "Status page URL", "Appearance", "", env="AGENT_WEB_STATUS_URL", url=True
    ),
    Setting(
        "site.docs_url",
        "Documentation URL",
        "Appearance",
        "",
        env="AGENT_WEB_DOCS_URL",
        url=True,
        description=(
            "User documentation for this deployment, linked from the account menu's Help and "
            "My settings. Empty hides the link."
        ),
    ),
    Setting(
        "site.contact_url",
        "Contact URL",
        "Appearance",
        "",
        env="AGENT_WEB_CONTACT_URL",
        url=True,
        mailto=True,
        description=(
            "A support page, or mailto: and one address, linked as Contact us under Help. "
            "Empty hides the link."
        ),
    ),
    Setting(
        "weather_enabled",
        "Local weather for the mascot",
        "Appearance",
        True,
        description=(
            "Sends the rounded place Cloudflare estimates for a user to Open-Meteo, whose free "
            "service is for non-commercial use."
        ),
        guide="operations.md#local-weather",
    ),
    Setting(
        "vscode_enabled",
        "VS Code in the browser",
        "Appearance",
        False,
        description=(
            "Lets owners open a chat's workspace in VS Code, with its files, an editor that saves "
            "to them and its terminals."
        ),
        guide="operations.md#vs-code-in-the-browser",
    ),
    Setting(
        "vscode_extensions",
        "VS Code extensions",
        "Appearance",
        DEFAULT_VSCODE_EXTENSIONS,
        check=lambda value: bool(_VSCODE_EXTENSIONS.fullmatch(value)),
        hint="Use publisher.name, publisher or *, separated by commas.",
        description=(
            "What owners may install from Open VSX: publisher.name, publisher, or * for any. "
            "Comma-separated; empty allows none."
        ),
        guide="operations.md#extensions",
    ),
    Setting(
        "compute.cloudlab_api_url",
        "CloudLab API URL",
        "Compute",
        "",
        env="AGENT_CLOUDLAB_API_URL",
        url=True,
        https_only=True,
        description=(
            "CloudLab's Portal API, https://boss.emulab.net:43794, not the portal's web address. "
            "Empty turns CloudLab off."
        ),
        guide="operations-compute.md#the-cloudlab-api-endpoint",
    ),
    Setting(
        "compute.registration_url",
        "Compute node registration URL",
        "Compute",
        "",
        env="AGENT_COMPUTE_REGISTRATION_URL",
        url=True,
        https_only=True,
    ),
    Setting("compute.poll_seconds", "Compute scheduling interval (seconds)", "Compute", 30, 5, 300),
    Setting(
        "compute.observation_seconds",
        "Compute observation interval (seconds)",
        "Compute",
        120,
        30,
        300,
    ),
    Setting("web_base_url", "Web app URL", "Sign-in", "", env="AGENT_WEB_BASE_URL", url=True),
    Setting(
        "repo_allowlist",
        "Repository allowlist",
        "Source control",
        "",
        env="AGENT_REPO_ALLOWLIST",
        description=(
            "Repositories every admitted user may work on through this deployment's GitHub App. "
            "Comma-separated owner/name or owner/*."
        ),
        guide="operations.md#who-may-run-a-job-against-which-repository",
    ),
    Setting("github_app_id", "GitHub App ID", "Source control", "", env="AGENT_GITHUB_APP_ID"),
    Setting(
        "github_app_client_id",
        "GitHub OAuth client ID",
        "Source control",
        "",
        env="AGENT_GITHUB_APP_CLIENT_ID",
    ),
    Setting(
        "github_app_client_secret",
        "GitHub OAuth client secret",
        "Source control",
        "",
        env="AGENT_GITHUB_APP_CLIENT_SECRET",
        secret=True,
    ),
    Setting(
        "github_app_private_key",
        "GitHub App private key",
        "Source control",
        "",
        env="AGENT_GITHUB_APP_PRIVATE_KEY",
        secret=True,
        description="PEM private key. When empty, the deployment's mounted key file is used.",
    ),
    Setting(
        "github_app_install_url",
        "GitHub installation URL",
        "Source control",
        "",
        env="AGENT_GITHUB_APP_INSTALL_URL",
        url=True,
        check=_github_install_url,
        hint="Use an https://github.com address.",
        description="An https://github.com URL, normally https://github.com/apps/<app-slug>/installations/new.",
    ),
    Setting(
        "github_api_url",
        "GitHub API URL",
        "Source control",
        "https://api.github.com",
        env="AGENT_GITHUB_API",
        url=True,
        https_only=True,
        check=_github_api_url,
        hint="Use an https:// address without a user name, password, query or fragment.",
        keep_refused_saved_value=True,
        description=(
            "Where GitHub requests go, with the App's credentials and owners' tokens. "
            "https:// only."
        ),
        guide="configuration.md#source-control",
    ),
    Setting(
        "gitlab_client_id",
        "GitLab OAuth client ID",
        "Source control",
        "",
        env="AGENT_GITLAB_OAUTH_CLIENT_ID",
    ),
    Setting(
        "gitlab_client_secret",
        "GitLab OAuth client secret",
        "Source control",
        "",
        env="AGENT_GITLAB_OAUTH_CLIENT_SECRET",
        secret=True,
    ),
    Setting(
        "gitlab_redirect_uri",
        "GitLab callback URL",
        "Source control",
        "",
        env="AGENT_GITLAB_OAUTH_REDIRECT_URI",
        url=True,
        check=_gitlab_redirect_uri,
        hint="Use an https:// address, or http://localhost for development.",
        description="The exact callback registered with GitLab. HTTPS, except http://localhost for development.",
    ),
    Setting(
        "github_coauthor",
        "Agent commit co-author",
        "Source control",
        "",
        env="AGENT_GITHUB_COAUTHOR",
        description=(
            "Named in agent commits as Name <email>, normally the App bot's noreply address. "
            "Empty names the owner only."
        ),
        guide="configuration.md#source-control",
    ),
    Setting(
        "mcp_public_base_url",
        "MCP OAuth callback base URL",
        "MCP",
        "",
        env="AGENT_MCP_PUBLIC_BASE_URL",
        url=True,
    ),
    Setting(
        "mcp_github_client_id",
        "GitHub MCP sign-in client ID",
        "MCP",
        "",
        env="AGENT_MCP_GITHUB_CLIENT_ID",
        description="Service-managed GitHub OAuth App or GitHub App used for MCP browser sign-in.",
    ),
    Setting(
        "mcp_github_client_secret",
        "GitHub MCP sign-in client secret",
        "MCP",
        "",
        env="AGENT_MCP_GITHUB_CLIENT_SECRET",
        secret=True,
        description="Register <public API base>/v1/agent/mcp/oauth/callback/github on this app.",
    ),
    Setting(
        ALERT_WEBHOOK_SETTING,
        "Alert webhook URL",
        "Operations",
        "",
        env="AGENT_ALERT_WEBHOOK_URL",
        secret=True,
        url=True,
        description=(
            "Where queue and server alerts are posted as JSON. Its host must resolve to public "
            "addresses only."
        ),
        guide="deployment-reliability.md#detection-after-deployment",
    ),
    # How long an idle resident process keeps running after its host goes quiet.
    Setting(
        "residency_ttl_s",
        "Residency lease duration (seconds)",
        "Operations",
        1800.0,
        120,
        86400,
        env="AGENT_RESIDENCY_TTL_S",
    ),
    Setting("queue_alert_after_s", "Queue alert age (seconds)", "Operations", 600.0, 60, 86400),
    Setting(
        "queue_monitor_interval_s", "Queue check interval (seconds)", "Operations", 60.0, 5, 3600
    ),
    Setting(
        "queue_alert_cooldown_s",
        "Alert reminder interval (seconds)",
        "Operations",
        1800.0,
        60,
        86400,
    ),
    Setting(
        "turns.max_queued_per_user",
        "Queued turns per user",
        "Operations",
        20,
        0,
        10_000,
        description=(
            "How many turns of one user may wait to start, administrators included; 0 means "
            "no limit. A new turn over it is refused with 429."
        ),
        guide="operations.md#queued-turns-per-user",
    ),
    Setting("max_attempts", "Maximum job attempts", "Operations", 3, 1, 20),
    Setting(
        "turns.max_running_per_user",
        "Running turns per user",
        "Operations",
        4,
        0,
        10_000,
        description=(
            "How many turns of one user, administrators included, may run at once. The rest "
            "wait in the queue. 0 means no limit."
        ),
        guide="operations.md#running-turns-per-user",
    ),
    Setting(
        # The capacity page serves at most 24 hours.
        "capacity_history_retention_s",
        "Capacity history retention (seconds)",
        "Operations",
        86400.0,
        3600,
        31536000,
    ),
    Setting(
        "attachments.max_file_bytes",
        "Maximum upload file size (bytes)",
        "Attachments",
        5242880,
        1,
        5242880,
    ),
    Setting(
        "attachments.max_total_bytes",
        "Maximum upload total size (bytes)",
        "Attachments",
        20971520,
        1,
        20971520,
    ),
    Setting("attachments.max_files", "Maximum upload file count", "Attachments", 50, 1, 50),
    Setting(
        "attachments.staged_retention_hours",
        "Abandoned upload retention (hours)",
        "Attachments",
        24,
        1,
        8760,
        description="Remove uploads this old only when no job or pending message holds them. Changes apply on the next maintenance pass.",
    ),
    # Attached bytes stay until the conversation is deleted, so per-turn bounds alone would not stop
    # one account from growing the database without end.
    Setting(
        "attachments.max_user_bytes",
        "Maximum stored upload bytes per user",
        "Attachments",
        1073741824,
        1,
        68719476736,
        description=(
            "Everything one user's uploads keep, staged or in conversations not yet "
            "deleted. Applies to subsequent uploads after settings synchronize."
        ),
    ),
    Setting("skills.max_skill_bytes", "Maximum skill size (bytes)", "Skills", 65536, 1, 65536),
    Setting(
        "skills.max_selection_bytes",
        "Maximum selected skill size (bytes)",
        "Skills",
        131072,
        1,
        131072,
    ),
    Setting("skills.max_selected", "Maximum selected skills", "Skills", 16, 1, 16),
    Setting("skills.max_library", "Maximum library skills", "Skills", 100, 1, 100),
    # Covers a decision in flight, yet a goal nothing is working on is noticed.
    Setting("goals.arm_after_seconds", "Goal activation delay (seconds)", "Goals", 60.0, 1, 3600),
    # A backstop for a path that forgot to schedule; every ordinary stop pauses the goal itself.
    Setting(
        "goals.stalled_after_seconds", "Goal stall timeout (seconds)", "Goals", 900.0, 60, 86400
    ),
    Setting("goals.max_wakeup_attempts", "Maximum goal wakeup attempts", "Goals", 5, 1, 100),
    # The first step; each retry doubles it up to goals.wakeup_backoff_max_seconds.
    Setting(
        "goals.wakeup_backoff_seconds", "Goal wakeup retry delay (seconds)", "Goals", 5.0, 0.1, 300
    ),
    Setting(
        "goals.wakeup_backoff_max_seconds",
        "Maximum goal retry delay (seconds)",
        "Goals",
        300.0,
        1,
        3600,
    ),
    Setting(
        "public_api_url",
        "Public API URL",
        "Sign-in",
        "",
        env="AGENT_PUBLIC_API_URL",
        url=True,
        description=(
            "This API's public address, with any proxy prefix, such as "
            "https://agent.example.com/api."
        ),
        guide="configuration.md#public-addresses",
    ),
    Setting(
        "pgadmin_url",
        "Private pgAdmin URL",
        "Database tools",
        "",
        env="AGENT_PGADMIN_URL",
        url=True,
        description=(
            "Where the control plane reaches pgAdmin, http://pgadmin:5050 for the bundled "
            "service. Empty turns pgAdmin off."
        ),
        guide="operations.md#pgadmin",
    ),
    Setting(
        "pgadmin_public_url",
        "Public pgAdmin proxy URL",
        "Database tools",
        "",
        env="AGENT_PGADMIN_PUBLIC_URL",
        url=True,
        description=(
            "Optional public URL ending in /admin/agent/pgadmin. Empty uses the web app URL "
            "followed by /api/admin/agent/pgadmin."
        ),
        guide="operations.md#pgadmin",
    ),
    Setting(
        "database_backup_download",
        "Allow database backup download",
        "Database tools",
        False,
        description=(
            "Lets administrators download a full database backup from Admin → Database. "
            "Each download is audited."
        ),
        guide="operations.md#database-backup-download",
    ),
    Setting(
        "control_signing_secret",
        "Host and worker signing key",
        "Security",
        "",
        env="AGENT_CONTROL_TOKEN_SECRET",
        secret=True,
        minimum_bytes=MINIMUM_CREDENTIAL_BYTES,
        description=(
            "A random key of at least 32 bytes. Replacing it ends running turns, and hosts "
            "must be set up again. While it is empty, no turn can start."
        ),
        guide="configuration.md#own-secrets",
    ),
    Setting(
        "source_control_encryption_key",
        "User credential encryption key",
        "Security",
        "",
        env="AGENT_SOURCE_CONTROL_ENCRYPTION_KEY",
        secret=True,
        minimum_bytes=MINIMUM_CREDENTIAL_BYTES,
        description=(
            "A random key of at least 32 bytes that protects the credentials users save. "
            "Changing it needs a separate re-encryption."
        ),
        guide="configuration.md#own-secrets",
    ),
    Setting(
        "compute_encryption_key",
        "Compute credential encryption key",
        "Security",
        "",
        env="AGENT_COMPUTE_SECRET_KEY",
        secret=True,
        minimum_bytes=32,
        description=(
            "A random key of at least 32 bytes that protects the cloud accounts and SSH keys "
            "under Compute. Changing it needs a separate re-encryption."
        ),
        guide="configuration.md#optional-compute-resource-management",
    ),
    Setting(
        "sandbox_manager_url_allowed_hosts",
        "Sandbox manager host allowlist",
        "Execution",
        "",
        env="AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS",
        description=(
            "Hosts, or scheme://host:port origins, that a server may name as its sandbox "
            "manager's address. Comma-separated; empty allows any host."
        ),
        guide="configuration.md#sandbox-manager-runtime-and-reporting",
    ),
    Setting(
        "default_execution_profile",
        "New session isolation policy",
        "Execution",
        "trusted-v1",
        env="AGENT_DEFAULT_EXECUTION_PROFILE",
        choices=("trusted-v1", "untrusted-kata-v1"),
        description=(
            "Isolation for new sessions; existing ones keep theirs. Public untrusted work needs "
            "untrusted-kata-v1 and a qualified Kata host."
        ),
        guide="operations.md#scheduling-and-runtime-attestation",
    ),
    Setting(
        "session_cookie_secure",
        "Require HTTPS session cookies",
        "Security",
        True,
        env="AGENT_SESSION_COOKIE_SECURE",
        description="Keep enabled for HTTPS deployments. Disable only for local HTTP development.",
    ),
    Setting(
        "trust_proxy_headers",
        "Trust forwarded client addresses",
        "Security",
        False,
        env="AGENT_TRUST_PROXY_HEADERS",
        description=(
            "Only for a reverse proxy of your own that is the only way to the control plane. "
            "The shipped edge needs nothing."
        ),
        guide="operations.md#the-edge-and-request-logs",
    ),
    Setting(
        "mcp_allow_private_targets",
        "Allow private MCP targets",
        "MCP",
        False,
        env="AGENT_MCP_ALLOW_PRIVATE_TARGETS",
        description="Allow MCP servers on private addresses. Turning it off ends open sessions with them.",
    ),
    Setting(
        "mcp_allow_plain_http",
        "Allow HTTP MCP targets",
        "MCP",
        False,
        env="AGENT_MCP_ALLOW_PLAIN_HTTP",
        description="Allow unencrypted HTTP MCP connections. Turning it off ends the open ones.",
    ),
    Setting(
        "streams.max_per_user",
        "Live streams per account",
        "Operations",
        24,
        1,
        1_000_000,
        env="AGENT_MAX_STREAMS_PER_USER",
        description=(
            "Live-update streams one account may hold open on one control-plane process. A "
            "browser tab holds one, plus one per open conversation."
        ),
        guide="configuration.md#behaviour-switches-read-by-the-control-plane",
    ),
    Setting(
        "runtime_registry_url",
        "Agent package registry",
        "Agent versions",
        "",
        env="AGENT_RUNTIME_REGISTRY_URL",
        check=_package_registry_url,
        hint="Use an https:// address, or http:// to this machine or a private service name.",
        description=(
            "The npm registry agent versions come from; empty uses the public one. Servers "
            "download from it after their next heartbeat."
        ),
        guide="configuration.md#behaviour-switches-read-by-the-control-plane",
    ),
    Setting(
        "api_docs",
        "Serve API documentation",
        "Operations",
        False,
        env="AGENT_API_DOCS",
        description=(
            "Serves /docs, /redoc and /openapi.json without sign-in. Keep off in production; "
            "the pages load scripts from a CDN."
        ),
        guide="configuration.md#behaviour-switches-read-by-the-control-plane",
    ),
)
SETTINGS += ACCOUNT_SETTINGS
#: None of these three has an environment name, so none is imported.
SETTINGS += MODEL_SIGN_IN_SETTINGS
SETTINGS += SIGN_IN_PROVIDER_SETTINGS
SETTINGS += SUBSCRIPTION_SETTINGS
SETTINGS_BY_KEY = {setting.key: setting for setting in SETTINGS}
_SETTINGS_BY_ENV = {setting.env: setting for setting in SETTINGS if setting.env}

_lock = threading.RLock()
_values: dict[str, SettingValue] | None = None
_revision = -1


def _cipher(key: str) -> CredentialCipher:
    secret = settings_root_key()
    if len(secret.encode()) < 32:
        raise SettingsEncryptionError(
            "A settings encryption key of at least 32 bytes is required to store secret settings"
        )
    return CredentialCipher(secret, domain=b"cloud-agent/admin-settings/v1/" + key.encode())


def _encode(setting: Setting, value: SettingValue) -> Any:
    if setting.secret and value:
        return {"ciphertext": _cipher(setting.key).encrypt(str(value))}
    return value


def _decode(
    encoded: Mapping[str, Any],
    problems: list[str],
    *,
    changed: Collection[str] = (),
) -> dict[str, SettingValue]:
    """Decrypt and check a stored snapshot, collecting what it cannot apply in ``problems``.

    A value this registry no longer accepts falls back to its default, and a stored pair out of
    order to both defaults, rather than refusing every setting at once. Two are kept: a key short of
    a newer minimum length, whose default is no key at all, and one marked
    ``keep_refused_saved_value``, whose default is another destination or transport. ``changed``
    keys stay strict. Decryption failures and unencrypted secrets always raise.
    """
    values: dict[str, SettingValue] = {}
    for setting in SETTINGS:
        value = encoded.get(setting.key, setting.default)
        if setting.secret and isinstance(value, dict) and set(value) == {"ciphertext"}:
            cipher = _cipher(setting.key)
            try:
                value = cipher.decrypt(value["ciphertext"])
            except CredentialCipherError:
                # Name the setting, never the value.
                raise SettingsEncryptionError(
                    f"Stored secret for {setting.label} could not be decrypted"
                ) from None
        elif setting.secret and value:
            raise ValueError(f"Unencrypted stored secret for {setting.label}")
        try:
            values[setting.key] = setting.validate(value, saved=True)
        except ValueError as exc:
            if setting.key in changed:
                raise
            if isinstance(exc, SettingTooShort):
                problems.append(f"{exc}; the saved value stays in use until it is replaced")
                values[setting.key] = value
            elif isinstance(exc, RefusedSettingKept):
                problems.append(
                    f"{exc}; the saved value is kept, and is not used until it is replaced"
                )
                values[setting.key] = value
            else:
                problems.append(f"{exc}; using the default instead")
                values[setting.key] = setting.default
    _validate_relations(values, problems, changed=changed)
    return values


def _validate_relations(
    values: dict[str, Any],
    problems: list[str] | None = None,
    *,
    changed: Collection[str] = (),
) -> None:
    for smaller, larger in (
        ("goals.arm_after_seconds", "goals.stalled_after_seconds"),
        ("attachments.max_file_bytes", "attachments.max_total_bytes"),
        ("attachments.max_total_bytes", "attachments.max_user_bytes"),
        ("skills.max_skill_bytes", "skills.max_selection_bytes"),
        ("goals.wakeup_backoff_seconds", "goals.wakeup_backoff_max_seconds"),
    ):
        if values[smaller] > values[larger]:
            message = (
                f"{SETTINGS_BY_KEY[smaller].label} cannot exceed {SETTINGS_BY_KEY[larger].label}"
            )
            if problems is None or smaller in changed or larger in changed:
                raise ValueError(message)
            # Every default pair is ordered. The two upload pairs share a key, whose default is also
            # its maximum: using it leaves the pair before still ordered.
            problems.append(f"{message}; using the defaults for both instead")
            values[smaller] = SETTINGS_BY_KEY[smaller].default
            values[larger] = SETTINGS_BY_KEY[larger].default


def encode_changes(changes: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a patch and encrypt its secrets; ``None`` resets registry defaults."""
    if not changes or len(changes) > len(SETTINGS):
        raise ValueError("Supply one or more known settings")
    checked: dict[str, SettingValue] = {}
    for key, value in changes.items():
        setting = SETTINGS_BY_KEY.get(key)
        if setting is None:
            raise ValueError("Unknown setting")
        if setting.key in checked:
            raise ValueError("Supply each setting only once")
        checked[setting.key] = setting.validate(setting.default if value is None else value)
    return {key: _encode(SETTINGS_BY_KEY[key], value) for key, value in checked.items()}


def validate_settings_update(previous: Mapping[str, Any], encoded: Mapping[str, Any]) -> None:
    """Validate an atomic update against the snapshot it replaces.

    Only the changed keys are held to this registry, so a value an earlier release saved cannot
    block the update that repairs it. Stored credential encryption keys stay stable.
    """
    changed = {
        key
        for key, value in encoded.items()
        if key in SETTINGS_BY_KEY and previous.get(key) != value
    }
    before, after = _decode(previous, []), _decode(encoded, [], changed=changed)
    for key in ("source_control_encryption_key", "compute_encryption_key"):
        if before[key] and before[key] != after[key]:
            raise ValueError(
                f"{SETTINGS_BY_KEY[key].label} cannot be replaced or reset without re-encrypting stored credentials"
            )
    for setting in SETTINGS:
        _refuse_moving_secret(setting, before, after, changed)


def with_stored_secrets(previous: Mapping[str, Any], encoded: Mapping[str, Any]) -> dict[str, Any]:
    """``encoded``, with a secret that was entered again unchanged as it is stored already.

    Two encryptions of one text differ. Call it after :func:`validate_settings_update`, which has
    to see that the secret was entered.
    """
    before, after = _decode(previous, []), _decode(encoded, [])
    kept = {
        setting.key: previous[setting.key]
        for setting in SETTINGS
        if setting.secret
        and previous.get(setting.key)
        and encoded.get(setting.key)
        and before[setting.key] == after[setting.key]
    }
    return {**encoded, **kept}


def recorded_changes(
    previous: Mapping[str, Any], encoded: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    """What the audit record says of an update; a setting nobody saved reads as its default."""
    return audited_changes(
        previous,
        encoded,
        unset={setting.key: setting.default for setting in SETTINGS if not setting.secret},
        secrets={setting.key for setting in SETTINGS if setting.secret},
    )


def _refuse_moving_secret(
    setting: Setting,
    before: Mapping[str, SettingValue],
    after: Mapping[str, SettingValue],
    changed: Collection[str],
) -> None:
    """Refuse to send a saved secret where it was not entered for.

    An administrator who can change where a write-only secret goes must not have it sent somewhere
    new without knowing it: a change to a setting in its ``sent_to`` needs the secret entered again,
    or cleared, in the same update.
    """
    if not setting.sent_to or not before[setting.key] or setting.key in changed:
        return
    moved = [SETTINGS_BY_KEY[key].label for key in setting.sent_to if before[key] != after[key]]
    if moved:
        names = " and ".join([", ".join(moved[:-1]), moved[-1]] if len(moved) > 1 else moved)
        raise InvalidSetting(
            setting.key,
            f"Enter {setting.label} again, or clear it, to change {names}: a saved secret "
            "is sent only where it was entered for.",
        )


def _parse_env_value(setting: Setting, raw: str) -> Any:
    """Convert one non-empty environment value, raising on an invalid one."""
    value: Any
    if setting.kind == "integer":
        value = int(raw)
    elif setting.kind == "number":
        value = float(raw)
    elif setting.kind == "boolean":
        if raw.lower() not in {"true", "false", "yes", "no", "1", "0"}:
            raise ValueError("invalid boolean")
        value = raw.lower() in {"true", "yes", "1"}
    else:
        value = raw.strip() if not setting.secret else raw
    if setting.key == "log_level":
        value = raw.strip().upper()
        value = {"WARN": "WARNING", "FATAL": "CRITICAL"}.get(value, value)
    elif setting.key == "log_format":
        normalized = raw.strip().lower()
        value = normalized if normalized in {"text", "json"} else "text"
    return setting.validate(value, saved=True)


def initial_settings() -> dict[str, Any]:
    """Import the registered environment variables, refusing an invalid value."""
    result: dict[str, Any] = {}
    values: dict[str, SettingValue] = {setting.key: setting.default for setting in SETTINGS}
    for setting in SETTINGS:
        value: Any = setting.default
        raw = os.environ.get(setting.env, "") if setting.env else ""
        if raw:
            try:
                value = _parse_env_value(setting, raw)
            except SettingTooShort:
                raise ValueError(
                    f"Invalid initial configuration for {setting.label} "
                    f"({setting.env}): use at least {setting.minimum_bytes} bytes"
                ) from None
            except (ValueError, OverflowError):
                raise ValueError(f"Invalid initial configuration for {setting.label}") from None
        values[setting.key] = value
        result[setting.key] = _encode(setting, value)
    _validate_relations(values)
    return result


def apply_settings(revision: int, encoded: Mapping[str, Any]) -> None:
    """Atomically adopt a committed snapshot, ignoring stale reads.

    A stored value this registry refuses is reported once per adopted revision, by key only.
    """
    global _values, _revision
    problems: list[str] = []
    adopted = False
    with _lock:
        if _values is not None and revision <= _revision:
            return
        values = _decode(encoded, problems)
        if revision >= _revision:
            adopted = revision != _revision
            logging_changed = _values is None or any(
                values[key] != _values[key] for key in ("log_level", "log_format")
            )
            _values, _revision = values, revision
            if logging_changed:
                apply_logging_settings(str(values["log_level"]), str(values["log_format"]))
    if adopted and problems:
        logger = get_logger(__name__)
        for problem in problems:
            logger.warning("saved setting not applied as stored: %s", problem)


def settings_response(revision: int, encoded: Mapping[str, Any]) -> dict[str, Any]:
    """Build the editor response with write-only secret status."""
    values = _decode(encoded, [])
    locked = {
        key for key in ("source_control_encryption_key", "compute_encryption_key") if values[key]
    }
    return {
        "revision": revision,
        "definitions": [
            {**setting.definition(), "read_only": setting.key in locked} for setting in SETTINGS
        ],
        "values": {
            setting.key: None if setting.secret else values[setting.key] for setting in SETTINGS
        },
        "secret_configured": {
            setting.key: bool(values[setting.key]) for setting in SETTINGS if setting.secret
        },
        "setup": setup_status(values),
    }


def setup_status(values: Mapping[str, SettingValue]) -> dict[str, Any]:
    """Report incomplete features using field names and status, never saved values."""
    groups: list[dict[str, Any]] = []
    configured = dict(values)
    mounted_key = os.environ.get("AGENT_GITHUB_APP_PRIVATE_KEY_PATH", "")
    if mounted_key and os.path.isfile(mounted_key) and os.access(mounted_key, os.R_OK):
        configured["github_app_private_key"] = True
    for key, label, required, fields in (
        ("sign_in", "Account mail links", True, ("web_base_url",)),
        (
            "execution",
            "Agent execution",
            True,
            ("control_signing_secret",),
        ),
        ("credentials", "User connections", True, ("source_control_encryption_key",)),
        (
            "github",
            "GitHub account connections",
            False,
            (
                "github_app_id",
                "github_app_client_id",
                "github_app_client_secret",
                "github_app_install_url",
                "github_app_private_key",
                "source_control_encryption_key",
            ),
        ),
        (
            "gitlab",
            "GitLab account connections",
            False,
            (
                "gitlab_client_id",
                "gitlab_client_secret",
                "gitlab_redirect_uri",
                "source_control_encryption_key",
            ),
        ),
        (
            "mcp_github",
            "GitHub MCP browser sign-in",
            False,
            ("mcp_github_client_id", "mcp_github_client_secret", "source_control_encryption_key"),
        ),
        ("compute", "Compute credential storage", False, ("compute_encryption_key",)),
    ):
        missing = [
            {"key": field, "label": SETTINGS_BY_KEY[field].label}
            for field in fields
            if not configured[field]
        ]
        # A shared encryption key alone does not mean an optional provider is enabled.
        started = any(values[field] for field in fields if field != "source_control_encryption_key")
        groups.append(
            {
                "key": key,
                "label": label,
                "required": required,
                "configured": not missing,
                "needs_setup": bool(missing) and (required or started),
                "missing": missing,
            }
        )
    root_key = settings_root_key()
    bootstrap_missing = []
    if len(root_key.encode()) < 32:
        bootstrap_missing.append(
            {"key": "AGENT_SETTINGS_ENCRYPTION_KEY", "label": "Settings encryption root key"}
        )
    return {
        "required": bool(bootstrap_missing) or any(group["needs_setup"] for group in groups),
        "groups": groups,
        "bootstrap_missing": bootstrap_missing,
    }


def get_setting(key: str) -> SettingValue:
    """Read the current snapshot, or a pre-startup/test default."""
    setting = SETTINGS_BY_KEY[key]
    with _lock:
        if _values is not None:
            return _values[key]
    if setting.env:
        raw = os.environ.get(setting.env)
        if raw:
            if setting.kind == "integer":
                return int(raw)
            if setting.kind == "number":
                return float(raw)
            if setting.kind == "boolean":
                return raw.lower() in {"true", "1", "yes"}
            return raw
    return setting.default


def integer_setting(key: str) -> int:
    """Read an integer setting."""
    return int(get_setting(key))


def number_setting(key: str) -> float:
    """Read a numeric setting."""
    return float(get_setting(key))


def text_setting(key: str) -> str:
    """Read a text setting."""
    return str(get_setting(key))


def boolean_setting(key: str) -> bool:
    """Read a boolean setting."""
    return bool(get_setting(key))


def application_name() -> str:
    """The deployment's application name, as the web app and every text users read show it."""
    return text_setting("site.app_name").strip() or DEFAULT_APPLICATION_NAME


def setting_env(name: str, default: str | None = None) -> str | None:
    """Read a setting, or an unregistered variable, by its environment name."""
    setting = _SETTINGS_BY_ENV.get(name)
    with _lock:
        if _values is not None and setting is not None:
            value = _values[setting.key]
            return str(value).lower() if isinstance(value, bool) else str(value)
    return os.environ.get(name, default)


def public_api_url() -> str:
    """This API's configured public base URL without a trailing slash, or ``""``.

    Read from the operator's setting only, never from request headers. Anything but an absolute
    HTTP(S) URL without credentials, query or fragment answers ``""``.
    """
    from urllib.parse import urlsplit

    raw = (setting_env("AGENT_PUBLIC_API_URL") or "").strip().rstrip("/")
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        return ""
    return raw


def settings_environment() -> dict[str, str]:
    """Build a provider configuration mapping from bootstrap and saved settings."""
    result = dict(os.environ)
    with _lock:
        if _values is not None:
            for env, setting in _SETTINGS_BY_ENV.items():
                value = _values[setting.key]
                result[env] = str(value).lower() if isinstance(value, bool) else str(value)
    return result


def weak_credentials() -> list[str]:
    """Name ``ADMIN_TOKEN`` if it is weak: refusing it would be a silent lock-out."""
    admin = (os.environ.get("ADMIN_TOKEN") or "").strip()
    return ["ADMIN_TOKEN"] if admin and len(admin.encode()) < MINIMUM_CREDENTIAL_BYTES else []


#: Keys a new deployment needs and nobody has to choose, generated only into the first settings row.
GENERATED_ON_FIRST_START = (
    "control_signing_secret",
    "source_control_encryption_key",
    "compute_encryption_key",
)


def first_settings() -> tuple[dict[str, Any], list[str]]:
    """The first settings row: the environment's import, plus the names of the keys it lacks.

    Without a settings root key no key can be stored, and the row is never seeded again. So one
    is refused: a row with empty keys would stop every later start, whatever is set by then.
    """
    if len(settings_root_key().encode()) < MINIMUM_CREDENTIAL_BYTES:
        raise SettingsEncryptionError(
            f"AGENT_SETTINGS_ENCRYPTION_KEY must be set to at least {MINIMUM_CREDENTIAL_BYTES} "
            "bytes before the first start; generate one with `openssl rand -base64 32`"
        )
    encoded = initial_settings()
    generated = []
    for key in GENERATED_ON_FIRST_START:
        setting = SETTINGS_BY_KEY[key]
        if not encoded.get(key):
            encoded[key] = _encode(setting, secrets.token_hex(32))
            generated.append(setting.env or key)
    return encoded, generated


async def initialize_settings(repository: SettingsRepository, *, seed: bool = True) -> None:
    """Seed once, then adopt the database rather than reimporting the environment."""
    revision, encoded = await repository.read_settings()
    if revision < 0:
        if seed:
            values, generated = first_settings()
            revision, encoded = await repository.seed_settings(values)
            if generated:
                get_logger(__name__).info(
                    "first settings row: generated %s, which the environment did not set",
                    ", ".join(generated),
                )
        else:
            # Only the main listener seeds the row from its environment.
            # A relay racing it must never seed blank integration credentials.
            for _ in range(300):
                await asyncio.sleep(0.1)
                revision, encoded = await repository.read_settings()
                if revision >= 0:
                    break
            else:
                raise RuntimeError(
                    "The main control plane must initialize admin settings before the relay starts"
                )
    apply_settings(revision, encoded)
    for name in weak_credentials():
        get_logger(__name__).warning(
            "agent_weak_credential %s is shorter than %d bytes; "
            "replace it with a value from `openssl rand -base64 32`",
            name,
            MINIMUM_CREDENTIAL_BYTES,
            extra={"event": "agent_weak_credential", "credential": name},
        )


#: How soon a saved change reaches a process that did not save it.
SYNCHRONIZE_INTERVAL_S = 5.0
#: Longest one read may take. A connection that stopped answering would otherwise be the last read.
SETTINGS_READ_DEADLINE_S = 30.0


async def synchronize_settings(repository: SettingsRepository) -> None:
    """Refresh every listener's snapshot; failed reads retain the last committed values."""
    logger = get_logger(__name__)
    succeeded = pass_recorder()
    while True:
        await asyncio.sleep(SYNCHRONIZE_INTERVAL_S)
        try:
            with _lock:
                current_revision = _revision
            async with asyncio.timeout(SETTINGS_READ_DEADLINE_S):
                revision, encoded = await repository.read_settings(after_revision=current_revision)
            if revision >= 0:
                apply_settings(revision, encoded)
            succeeded()
        except (ValueError, SettingsEncryptionError) as exc:
            # Raised by decoding the snapshot, and worded to name a setting
            # without its value; the type alone left nothing to act on.
            logger.warning("settings synchronization failed (%s: %s)", type(exc).__name__, exc)
        except Exception as exc:
            logger.warning("settings synchronization failed (%s)", type(exc).__name__)


def reset_settings() -> None:
    """Release the process snapshot when a listener stops (also useful for test isolation)."""
    global _values, _revision
    with _lock:
        _values, _revision = None, -1
