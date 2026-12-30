"""Settings → Integrations: the services outside that tasks use."""

from __future__ import annotations

from cloud_agent.domain.github_app_key import is_app_key
from cloud_agent.domain.source_control import (
    github_api_url_is_usable,
    github_install_url_is_usable,
    gitlab_redirect_uri_is_usable,
)
from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage
from cloud_agent_shared.host_settings import Consequence


def _github_install_url(value: str) -> bool:
    return not value or github_install_url_is_usable(value)


def _gitlab_redirect_uri(value: str) -> bool:
    return not value or gitlab_redirect_uri_is_usable(value)


PAGE = SettingsPage(
    key="integrations",
    title="Integrations",
    section="Work",
    groups=(
        SettingGroup(
            "GitHub",
            (
                Setting(
                    "github_app_id",
                    "App ID",
                    former_label="GitHub App ID",
                    default="",
                    env="AGENT_GITHUB_APP_ID",
                ),
                Setting(
                    "github_app_client_id",
                    "OAuth client ID",
                    former_label="GitHub OAuth client ID",
                    default="",
                    env="AGENT_GITHUB_APP_CLIENT_ID",
                ),
                Setting(
                    "github_app_client_secret",
                    "OAuth client secret",
                    former_label="GitHub OAuth client secret",
                    default="",
                    secret=True,
                    env="AGENT_GITHUB_APP_CLIENT_SECRET",
                    # Withdrawing an owner's authorization sends it there.
                    sent_to=("github_api_url",),
                ),
                Setting(
                    "github_app_private_key",
                    "Private key",
                    former_label="GitHub App private key",
                    default="",
                    secret=True,
                    env="AGENT_GITHUB_APP_PRIVATE_KEY",
                    mounted_env="AGENT_GITHUB_APP_PRIVATE_KEY_PATH",
                    mounted_check=is_app_key,
                    # What it signs is sent there, and is as good as the App's own sign-in.
                    sent_to=("github_api_url",),
                    description=(
                        "PEM private key. It is used before the deployment's mounted key file."
                    ),
                ),
                Setting(
                    "github_app_install_url",
                    "Installation page",
                    former_label="GitHub installation URL",
                    default="",
                    url=True,
                    check=_github_install_url,
                    hint="Use an https://github.com address.",
                    env="AGENT_GITHUB_APP_INSTALL_URL",
                    description=(
                        "An https://github.com URL, normally "
                        "https://github.com/apps/<app-slug>/installations/new."
                    ),
                ),
                Setting(
                    "github_coauthor",
                    "Commit co-author",
                    former_label="Agent commit co-author",
                    search_words="users.noreply.github.com",
                    default="",
                    env="AGENT_GITHUB_COAUTHOR",
                    description=(
                        "Named in agent commits as Name <email>, normally the App bot's noreply "
                        "address. Empty names the owner only."
                    ),
                    guide="configuration.md#source-control",
                ),
            ),
        ),
        SettingGroup(
            "GitLab",
            (
                Setting(
                    "gitlab_client_id",
                    "OAuth client ID",
                    former_label="GitLab OAuth client ID",
                    default="",
                    env="AGENT_GITLAB_OAUTH_CLIENT_ID",
                ),
                Setting(
                    "gitlab_client_secret",
                    "OAuth client secret",
                    former_label="GitLab OAuth client secret",
                    default="",
                    secret=True,
                    env="AGENT_GITLAB_OAUTH_CLIENT_SECRET",
                ),
                Setting(
                    "gitlab_redirect_uri",
                    "Callback address",
                    former_label="GitLab callback URL",
                    default="",
                    url=True,
                    check=_gitlab_redirect_uri,
                    hint="Use an https:// address, or http://localhost for development.",
                    env="AGENT_GITLAB_OAUTH_REDIRECT_URI",
                    description=(
                        "The exact callback registered with GitLab. HTTPS, except http://localhost "
                        "for development."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Repositories",
            (
                Setting(
                    "repo_allowlist",
                    "Allowed repositories",
                    former_label="Repository allowlist",
                    default="",
                    comma_separated=True,
                    env="AGENT_REPO_ALLOWLIST",
                    description=(
                        "Repositories every admitted user may work on through this deployment's "
                        "GitHub App. Comma-separated owner/name or owner/*."
                    ),
                    guide="operations.md#who-may-run-a-job-against-which-repository",
                ),
            ),
        ),
        SettingGroup(
            "MCP",
            (
                Setting(
                    "mcp_registry_url",
                    "Registry",
                    former_label="MCP registry URL",
                    default="https://registry.modelcontextprotocol.io",
                    url=True,
                    https_only=True,
                ),
                Setting(
                    "mcp_github_client_id",
                    "GitHub client ID",
                    former_label="GitHub MCP sign-in client ID",
                    default="",
                    env="AGENT_MCP_GITHUB_CLIENT_ID",
                    description=(
                        "Service-managed GitHub OAuth App or GitHub App used for MCP browser "
                        "sign-in."
                    ),
                ),
                Setting(
                    "mcp_github_client_secret",
                    "GitHub client secret",
                    former_label="GitHub MCP sign-in client secret",
                    default="",
                    secret=True,
                    env="AGENT_MCP_GITHUB_CLIENT_SECRET",
                    description=(
                        "Register <public API base>/v1/agent/mcp/oauth/callback/github on this app."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Web search",
            (
                Setting(
                    "web_search_provider",
                    "Search with",
                    former_label="Web search provider",
                    default="auto",
                    choices={
                        "auto": "The first with a key",
                        "serper": "Serper",
                        "brave": "Brave Search",
                        "parallel": "Parallel",
                    },
                    env="WEB_SEARCH_PROVIDER",
                    description=(
                        "The search service behind the built-in web search tool. Auto picks "
                        "Serper, then Brave, then Parallel, among those with a key."
                    ),
                    guide="configuration.md#web-search",
                ),
                Setting(
                    "serper_api_key",
                    "Serper API key",
                    default="",
                    secret=True,
                    env="SERPER_API_KEY",
                    description=(
                        "Enables Serper.dev for web search. The key stays in the control plane and "
                        "never enters a sandbox."
                    ),
                    guide="configuration.md#web-search",
                ),
                Setting(
                    "brave_search_api_key",
                    "Brave Search API key",
                    default="",
                    secret=True,
                    env="BRAVE_SEARCH_API_KEY",
                    description=(
                        "Enables Brave Search for web search. Review Brave's retention and "
                        "end-user terms before adding a key."
                    ),
                    guide="configuration.md#web-search",
                ),
                Setting(
                    "parallel_api_key",
                    "Parallel API key",
                    default="",
                    secret=True,
                    env="PARALLEL_API_KEY",
                    description=(
                        "Enables Parallel Search for web search. Review Parallel's data-use, "
                        "retention and end-user terms before adding a key."
                    ),
                    guide="configuration.md#web-search",
                ),
            ),
        ),
        SettingGroup(
            "GitHub and GitLab requests",
            (
                Setting(
                    "github_api_url",
                    "GitHub API address",
                    former_label="GitHub API URL",
                    default="https://api.github.com",
                    url=True,
                    https_only=True,
                    check=github_api_url_is_usable,  # Never empty: the App needs an API.
                    hint=(
                        "Use an https:// address without a user name, password, query or fragment."
                    ),
                    keep_refused_saved_value=True,
                    env="AGENT_GITHUB_API",
                    description=(
                        "Another way to github.com's API, such as a proxy. Another GitHub server "
                        "does not work. After a change, users connect GitHub again."
                    ),
                    guide="configuration.md#source-control",
                    consequence=Consequence(count="github_tokens", when="set"),
                ),
                Setting(
                    "github_request_timeout_s",
                    "GitHub timeout",
                    former_label="GitHub request timeout (seconds)",
                    default=30.0,
                    minimum=0.1,
                    maximum=300,
                    unit="seconds",
                ),
                # Bounds how long a revoked permission still reads as granted.
                Setting(
                    "github_repository_cache_s",
                    "Keep GitHub repository lists for",
                    former_label="GitHub repository cache duration (seconds)",
                    default=60.0,
                    minimum=1,
                    maximum=3600,
                    unit="seconds",
                ),
                # Also the Retry-After a caller refused in the meantime is given.
                Setting(
                    "github_reload_interval_s",
                    "Retry GitHub setup every",
                    former_label="GitHub configuration retry interval (seconds)",
                    default=30.0,
                    minimum=1,
                    maximum=3600,
                    unit="seconds",
                ),
                Setting(
                    "gitlab_request_timeout_s",
                    "GitLab timeout",
                    former_label="GitLab request timeout (seconds)",
                    default=20.0,
                    minimum=0.1,
                    maximum=300,
                    unit="seconds",
                ),
            ),
            advanced=True,
        ),
        SettingGroup(
            "MCP connections",
            (
                Setting(
                    "mcp_public_base_url",
                    "OAuth callback address",
                    former_label="MCP OAuth callback base URL",
                    default="",
                    url=True,
                    env="AGENT_MCP_PUBLIC_BASE_URL",
                ),
                Setting(
                    "mcp_request_timeout_s",
                    "Request timeout",
                    former_label="MCP request timeout (seconds)",
                    default=120.0,
                    minimum=0.1,
                    maximum=300,
                    unit="seconds",
                ),
                Setting(
                    "mcp_connect_timeout_s",
                    "Connection timeout",
                    former_label="MCP connection timeout (seconds)",
                    default=10.0,
                    minimum=0.1,
                    maximum=300,
                    unit="seconds",
                ),
                Setting(
                    "mcp_metadata_timeout_s",
                    "Metadata timeout",
                    former_label="MCP metadata timeout (seconds)",
                    default=20.0,
                    minimum=0.1,
                    maximum=300,
                    unit="seconds",
                ),
                Setting(
                    "mcp_allow_private_targets",
                    "Private addresses",
                    former_label="Allow private MCP targets",
                    default=False,
                    applies_to="New connections",
                    consequence=Consequence(
                        "Users can reach addresses inside your network.", to=True
                    ),
                    env="AGENT_MCP_ALLOW_PRIVATE_TARGETS",
                    description=(
                        "Allow MCP servers on private addresses. Turning it off ends open sessions "
                        "with them."
                    ),
                ),
                Setting(
                    "mcp_allow_plain_http",
                    "Plain HTTP",
                    former_label="Allow HTTP MCP targets",
                    default=False,
                    applies_to="New connections",
                    env="AGENT_MCP_ALLOW_PLAIN_HTTP",
                    description=(
                        "Allow unencrypted HTTP MCP connections. Turning it off ends the open ones."
                    ),
                ),
            ),
            advanced=True,
        ),
        SettingGroup(
            "MCP registry refresh",
            (
                Setting(
                    "mcp_catalog_sync_seconds",
                    "Refresh every",
                    former_label="MCP catalog refresh interval (seconds)",
                    default=3600.0,
                    minimum=1,
                    maximum=86_400,
                    unit="seconds",
                ),
                Setting(
                    "mcp_catalog_retry_seconds",
                    "Retry after",
                    former_label="MCP catalog retry interval (seconds)",
                    default=300.0,
                    minimum=1,
                    maximum=3600,
                    unit="seconds",
                ),
                Setting(
                    "mcp_catalog_sync_timeout_s",
                    "Refresh timeout",
                    former_label="MCP catalog refresh timeout (seconds)",
                    default=240.0,
                    minimum=0.1,
                    maximum=600,
                    unit="seconds",
                ),
                Setting(
                    "mcp_catalog_request_timeout_s",
                    "Request timeout",
                    former_label="MCP catalog request timeout (seconds)",
                    default=15.0,
                    minimum=0.1,
                    maximum=300,
                    unit="seconds",
                ),
                Setting(
                    "mcp_catalog_storage_timeout_s",
                    "Storage timeout",
                    former_label="MCP catalog storage timeout (seconds)",
                    default=10.0,
                    minimum=0.1,
                    maximum=300,
                    unit="seconds",
                ),
            ),
            advanced=True,
        ),
    ),
)
