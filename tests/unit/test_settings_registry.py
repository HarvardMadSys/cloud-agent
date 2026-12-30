"""Settings import, runtime snapshots, encryption, and public display boundaries."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx
import pytest
from tests.support.setting_values import another_value

from cloud_agent import settings
from cloud_agent.accounts.delivery import DeliveryMailer
from cloud_agent.app import create_app, create_mcp_app
from cloud_agent.settings import SettingsEncryptionError
from cloud_agent.source_control.source_control_runtime import _GITHUB_ENV_KEYS, _GITLAB_ENV_KEYS
from cloud_agent.task_titles import fallback_title


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch):
    settings.reset_settings()
    for definition in settings.SETTINGS:
        for name in filter(None, (definition.env, definition.mounted_env)):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "test-settings-session-key-32-bytes-long")
    yield
    settings.reset_settings()


class Repository:
    def __init__(self):
        self.revision = -1
        self.values: dict[str, Any] = {}
        self.seeds = 0

    async def read_settings(self, *, after_revision=-1):
        return (self.revision, self.values) if self.revision > after_revision else (-1, {})

    async def seed_settings(self, values):
        self.seeds += 1
        if self.revision < 0:
            self.revision, self.values = 1, dict(values)
        else:
            merged = {**values, **self.values}
            if merged != self.values:
                self.revision += 1
                self.values = merged
        return self.revision, self.values


async def test_environment_is_imported_once_and_saved_reset_ignores_later_env(monkeypatch):
    monkeypatch.setenv("AGENT_GITHUB_API", "https://release.example")
    repository = Repository()
    await settings.initialize_settings(repository)
    assert settings.text_setting("github_api_url") == "https://release.example"
    monkeypatch.setenv("AGENT_GITHUB_API", "https://changed-env.example")
    await settings.initialize_settings(repository)
    assert repository.seeds == 1
    assert settings.setting_env("AGENT_GITHUB_API") == "https://release.example"
    repository.values.update(settings.encode_changes({"github_api_url": None}))
    settings.apply_settings(2, repository.values)
    assert settings.setting_env("AGENT_GITHUB_API") == "https://api.github.com"
    assert settings.settings_environment()["AGENT_GITHUB_API"] == "https://api.github.com"
    assert __import__("os").environ["AGENT_GITHUB_API"] == "https://changed-env.example"


def test_secrets_are_encrypted_imported_write_only_and_bound_to_their_key(monkeypatch):
    secret = "test-dispatch-secret-unique-value"
    monkeypatch.setenv("AGENT_MCP_GITHUB_CLIENT_SECRET", secret)
    encoded = settings.initial_settings()
    assert secret not in json.dumps(encoded)
    settings.apply_settings(1, encoded)
    assert settings.setting_env("AGENT_MCP_GITHUB_CLIENT_SECRET") == secret
    view = settings.settings_response(1, encoded)
    assert view["values"]["mcp_github_client_secret"] is None
    assert view["secret_configured"]["mcp_github_client_secret"] is True
    assert secret not in json.dumps(view)
    moved = {**encoded, "serper_api_key": encoded["mcp_github_client_secret"]}
    with pytest.raises(SettingsEncryptionError):
        settings.validate_settings_update(encoded, moved)


def test_secret_configuration_requires_a_stable_key(monkeypatch):
    monkeypatch.delenv("AGENT_SETTINGS_ENCRYPTION_KEY", raising=False)
    with pytest.raises(SettingsEncryptionError):
        settings.encode_changes({"serper_api_key": "secret-that-must-never-be-persisted"})
    assert settings.encode_changes({"serper_api_key": None}) == {"serper_api_key": None}


def test_unchanged_and_stale_snapshots_do_not_decode_secrets(monkeypatch):
    settings.apply_settings(3, {"site.app_name": "Current"})

    def unexpected_decode(*_args):
        pytest.fail("an already adopted revision must not be decoded again")

    monkeypatch.setattr(settings, "_decode", unexpected_decode)
    settings.apply_settings(3, {"serper_api_key": "invalid"})
    settings.apply_settings(2, {"serper_api_key": "invalid"})
    assert settings.text_setting("site.app_name") == "Current"


async def test_synchronization_polls_from_last_successfully_adopted_revision(monkeypatch):
    repository = Repository()
    requested = []
    snapshots = [
        (2, {"serper_api_key": "plaintext"}),
        (2, {"site.app_name": "Next"}),
        (-1, {}),
    ]

    async def read(*, after_revision):
        requested.append(after_revision)
        return snapshots.pop(0)

    async def tick(_delay):
        if not snapshots:
            raise asyncio.CancelledError

    settings.apply_settings(1, {"site.app_name": "Current"})
    monkeypatch.setattr(repository, "read_settings", read)
    monkeypatch.setattr(settings.asyncio, "sleep", tick)
    with pytest.raises(asyncio.CancelledError):
        await settings.synchronize_settings(repository)
    assert requested == [1, 1, 2]
    assert settings.text_setting("site.app_name") == "Next"


@pytest.mark.parametrize("value", [True, "5", float("inf"), 10**1000, -1])
def test_invalid_numeric_values_are_refused_without_echo(value):
    with pytest.raises(ValueError, match="Invalid value for"):
        settings.encode_changes({"max_attempts": value})


def test_a_refused_port_is_named_without_its_unit():
    with pytest.raises(ValueError) as cause:
        settings.encode_changes({"accounts.smtp_port": 65_536})
    assert str(cause.value) == "Invalid value for SMTP port (accounts.smtp_port)"


def test_a_text_over_its_limit_is_refused_with_the_limit():
    """The Terms of Service take a text of ordinary length; most settings are shorter."""
    terms = "You agree to use the service responsibly. " * 1000
    assert settings.encode_changes({"accounts.terms_text": terms})
    with pytest.raises(ValueError, match="use at most 50,000 characters"):
        settings.encode_changes({"accounts.terms_text": terms * 2})
    with pytest.raises(ValueError, match="use at most 4,096 characters"):
        settings.encode_changes({"site.app_name": "x" * 4097})
    limits = {
        key: settings.SETTINGS_BY_KEY[key].definition().get("maximum_length")
        for key in ("accounts.terms_text", "site.app_name", "max_attempts")
    }
    assert limits == {"accounts.terms_text": 50_000, "site.app_name": 4096, "max_attempts": None}


def test_merged_validation_refuses_inconsistent_limits():
    initial = settings.initial_settings()
    values = {**initial, **settings.encode_changes({"attachments.max_total_bytes": 100})}
    with pytest.raises(ValueError, match="cannot exceed"):
        settings.validate_settings_update(initial, values)
    values = {
        **initial,
        **settings.encode_changes(
            {"goals.arm_after_seconds": 1000, "goals.stalled_after_seconds": 60}
        ),
    }
    with pytest.raises(ValueError, match="cannot exceed"):
        settings.validate_settings_update(initial, values)


@pytest.mark.parametrize(
    ("changed", "value"),
    [("goals.wakeup_backoff_seconds", 20.0), ("goals.wakeup_backoff_max_seconds", 1.0)],
)
def test_a_crossed_pair_is_refused_first_at_what_was_changed(changed: str, value: int) -> None:
    initial = {**settings.initial_settings(), "goals.wakeup_backoff_max_seconds": 10.0}
    refused: dict[str, ValueError] = {}
    settings.validate_settings_update(
        initial, {**initial, **settings.encode_changes({changed: value})}, refused
    )
    assert set(refused) == {"goals.wakeup_backoff_seconds", "goals.wakeup_backoff_max_seconds"}
    assert next(iter(refused)) == changed


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == settings.__name__ and record.levelno == logging.WARNING
    ]


async def test_a_stored_value_this_release_refuses_does_not_stop_startup(caplog):
    """A narrower bound in a later release must not lock every listener out.

    The value falls back to its default, and the key — never the value — is
    logged once for the revision that carries it, not on every synchronization.
    """
    repository = Repository()
    repository.revision = 3
    repository.values = {**settings.initial_settings(), "skills.max_selected": 48}
    caplog.set_level(logging.WARNING, logger=settings.__name__)

    await settings.initialize_settings(repository)

    assert settings.integer_setting("skills.max_selected") == 16
    view = settings.settings_response(3, repository.values)
    assert view["values"]["skills.max_selected"] == 16
    logged = _warnings(caplog)
    assert len(logged) == 1
    assert "skills.max_selected" in logged[0]
    assert "48" not in logged[0]
    settings.apply_settings(3, repository.values)
    assert len(_warnings(caplog)) == 1


async def test_a_setting_an_earlier_release_stored_and_this_one_retired_is_ignored(caplog):
    """A deployment keeps the keys its first start wrote, a retired one included.

    ``task_titles.max_chars`` cut every automatic title to 36 characters. It is
    gone: the stored 36 must neither stop startup nor still cut a title.
    """
    repository = Repository()
    repository.revision = 2
    repository.values = {**settings.initial_settings(), "task_titles.max_chars": 36}
    caplog.set_level(logging.WARNING, logger=settings.__name__)

    await settings.initialize_settings(repository)

    assert "task_titles.max_chars" not in settings.SETTINGS_BY_KEY
    assert "task_titles.max_chars" not in settings.settings_response(2, repository.values)["values"]
    assert _warnings(caplog) == []
    assert len(fallback_title("Explain why the nightly export job writes duplicate rows")) > 36


def test_one_key_at_a_time_repairs_every_stored_value_this_release_refuses():
    """The editor saves one key per request; neither bad key may block the other."""
    stored = {
        **settings.initial_settings(),
        "skills.max_selected": 48,
        "max_attempts": 50,
    }
    for key in ("skills.max_selected", "max_attempts"):
        update = {**stored, **settings.encode_changes({key: None})}
        settings.validate_settings_update(stored, update)
        stored = update
    unrelated = {**stored, **settings.encode_changes({"github_api_url": "https://main.example"})}
    settings.validate_settings_update(stored, unrelated)


def test_a_stored_pair_out_of_order_falls_back_to_both_defaults():
    stored = {
        **settings.initial_settings(),
        "goals.wakeup_backoff_seconds": 100.0,
        "goals.wakeup_backoff_max_seconds": 50.0,
    }
    settings.apply_settings(1, stored)
    assert settings.number_setting("goals.wakeup_backoff_seconds") == 5.0
    assert settings.number_setting("goals.wakeup_backoff_max_seconds") == 300.0
    # A pair the update does not touch does not block it either.
    settings.validate_settings_update(
        stored, {**stored, **settings.encode_changes({"github_api_url": "https://main.example"})}
    )


_KEYS_WITH_A_MINIMUM = (
    "control_signing_secret",
    "compute_encryption_key",
)


@pytest.mark.parametrize("key", _KEYS_WITH_A_MINIMUM)
def test_a_short_signing_key_or_credential_is_refused_when_new_and_reported_when_saved(
    key, monkeypatch, caplog
):
    """The HMAC key's tokens sit inside every sandbox, a ready offline oracle.

    The editor, the API and a new deployment's environment refuse a value a
    person could have typed; the editor reads the floor from the definition. A
    saved one still loads, and is reported by name until it is replaced: the
    default is no key at all, which would orphan everything it signed.
    """
    definition = settings.SETTINGS_BY_KEY[key]
    assert definition.definition()["minimum_bytes"] == settings.MINIMUM_CREDENTIAL_BYTES == 32
    with pytest.raises(ValueError, match="at least 32 bytes") as short:
        settings.encode_changes({key: "cloudagent2026"})
    assert "cloudagent2026" not in str(short.value)
    assert settings.encode_changes({key: "k" * 32})[key]
    # Clearing a new one is still a supported answer.
    assert settings.encode_changes({key: None}) == {key: None}
    assert definition.env
    monkeypatch.setenv(definition.env, "k" * 31)
    with pytest.raises(ValueError, match="at least 32 bytes") as refused:
        settings.initial_settings()
    assert definition.env in str(refused.value)
    assert "k" * 31 not in str(refused.value)
    monkeypatch.delenv(definition.env)
    stored = {**settings.initial_settings(), key: settings._encode(definition, "k" * 31)}
    caplog.set_level(logging.WARNING, logger=settings.__name__)
    settings.apply_settings(1, stored)
    assert settings.text_setting(key) == "k" * 31
    assert settings.setting_env(definition.env) == "k" * 31
    logged = _warnings(caplog)
    assert len(logged) == 1
    assert key in logged[0]
    assert "k" * 31 not in logged[0]
    settings.validate_settings_update(
        stored, {**stored, **settings.encode_changes({"github_api_url": "https://main.example"})}
    )


def test_a_saved_short_signing_key_keeps_its_hosts_working():
    """Refusing it on load would invalidate every host and worker credential."""
    from cloud_agent import tokens

    definition = settings.SETTINGS_BY_KEY["control_signing_secret"]
    stored = {
        **settings.initial_settings(),
        "control_signing_secret": settings._encode(definition, "a-short-saved-key"),
    }
    settings.apply_settings(1, stored)
    minted = tokens.mint_worker_token(job_id="ajob_1", attempt_id=1, lease_generation=1)
    assert tokens.parse_worker_token(minted)["job_id"] == "ajob_1"


def test_an_undecryptable_stored_secret_still_fails_closed(monkeypatch):
    monkeypatch.setenv("AGENT_MCP_GITHUB_CLIENT_SECRET", "test-dispatch-secret-unique-value")
    encoded = settings.initial_settings()
    moved = {**encoded, "serper_api_key": encoded["mcp_github_client_secret"]}
    with pytest.raises(SettingsEncryptionError):
        settings.apply_settings(1, moved)
    with pytest.raises(ValueError, match="Unencrypted stored secret"):
        settings.apply_settings(1, {**encoded, "serper_api_key": "plaintext"})


async def test_a_secret_that_cannot_be_decrypted_is_named_in_the_log(monkeypatch, caplog):
    """Which stored credential failed is what an operator can act on; never its value."""
    monkeypatch.setenv("AGENT_MCP_GITHUB_CLIENT_SECRET", "test-dispatch-secret-unique-value")
    encoded = settings.initial_settings()
    repository = Repository()
    repository.revision = 2
    repository.values = {**encoded, "serper_api_key": encoded["mcp_github_client_secret"]}
    ticks = 0

    async def tick(_delay):
        nonlocal ticks
        ticks += 1
        if ticks > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(settings.asyncio, "sleep", tick)
    caplog.set_level(logging.WARNING, logger=settings.__name__)
    with pytest.raises(asyncio.CancelledError):
        await settings.synchronize_settings(repository)
    assert _warnings(caplog) == [
        "settings synchronization failed "
        "(SettingsEncryptionError: Stored secret for Serper API key (serper_api_key) could not be decrypted)"
    ]


@pytest.mark.parametrize("key", ["mcp_registry_url"])
@pytest.mark.parametrize("url", ["http://example.com", "https://example.com?token=sensitive"])
def test_https_integrations_refuse_unusable_urls(key, url):
    with pytest.raises(ValueError) as cause:
        settings.encode_changes({key: url})
    assert "sensitive" not in str(cause.value)


def test_a_url_policy_is_declared_only_on_url_settings():
    """The HTTPS and mailto policies are checked as part of a URL's own check.

    Declared on a setting that is not a URL, one would be ignored without a
    word, and the value it was meant to restrict would be accepted as text.
    """
    misdeclared = [
        definition.key
        for definition in settings.SETTINGS
        if (definition.https_only or definition.mailto) and not definition.url
    ]
    assert misdeclared == []


@pytest.mark.parametrize(
    ("key", "value", "hint"),
    [
        (
            "site.status_url",
            "status page please",
            "Use an http:// or https:// address without a fragment.",
        ),
        (
            "site.contact_url",
            "contact us",
            "Use an http:// or https:// address without a fragment, or mailto: and one address.",
        ),
        (
            "compute.cloudlab_api_url",
            "http://boss.emulab.net:43794",
            "Use an https:// address without a query or fragment.",
        ),
        (
            "github_app_install_url",
            "https://example.com/apps",
            "Use an https://github.com address.",
        ),
    ],
)
def test_a_refused_link_says_which_links_its_setting_takes(key, value, hint):
    label = settings.SETTINGS_BY_KEY[key].label
    with pytest.raises(ValueError) as cause:
        settings.encode_changes({key: value})
    assert str(cause.value) == f"Invalid value for {label} ({key}). {hint}"


@pytest.mark.parametrize(
    "url",
    [
        "http://api.github.com",
        "https://sensitive@api.github.com",
        "https://api.github.com?",
        "https://api.github.com\\@example.com",
        "https://github.example.org:sensitive/api/v3",
        "",
    ],
)
def test_the_github_api_url_takes_https_and_nothing_its_credentials_could_leak_through(url):
    """Every request to it carries the App's JWT, an installation token or an owner's token."""
    with pytest.raises(settings.InvalidSetting) as cause:
        settings.encode_changes({"github_api_url": url})
    assert cause.value.key == "github_api_url"
    assert "sensitive" not in str(cause.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.github.com",
        "https://github.example.org:8443/api/v3/",
    ],
)
def test_the_github_api_url_takes_github_and_github_enterprise_server(url):
    encoded = settings.encode_changes({"github_api_url": url})
    settings.apply_settings(1, {**settings.initial_settings(), **encoded})
    assert settings.setting_env("AGENT_GITHUB_API") == url


def test_a_saved_github_api_url_this_release_refuses_is_kept_and_refused_by_the_app(caplog):
    """Its default is github.com: replacing it would send the App's credentials there.

    The value is kept and reported by key, never by value, and the App refuses
    to load with it, so nothing is sent until an administrator replaces it.
    """
    from cloud_agent.source_control.github_app import AppConfig, GitHubApiUrlUnusable

    stored = {**settings.initial_settings(), "github_api_url": "http://github.example.org/api/v3"}
    caplog.set_level(logging.WARNING, logger=settings.__name__)

    settings.apply_settings(1, stored)

    assert settings.setting_env("AGENT_GITHUB_API") == "http://github.example.org/api/v3"
    [logged] = _warnings(caplog)
    assert "github_api_url" in logged and "github.example.org" not in logged
    with pytest.raises(GitHubApiUrlUnusable):
        AppConfig.from_env(
            {
                **settings.settings_environment(),
                "AGENT_GITHUB_APP_ID": "12345",
                "AGENT_GITHUB_APP_PRIVATE_KEY": "a configured key",
            }
        )
    # Another setting still saves; this one only as a URL the App can use.
    settings.validate_settings_update(
        stored, {**stored, **settings.encode_changes({"max_attempts": 3})}
    )
    with pytest.raises(settings.InvalidSetting):
        settings.validate_settings_update(stored, {**stored, "github_api_url": ""})


def test_a_first_start_refuses_an_unusable_github_api_url(monkeypatch):
    monkeypatch.setenv("AGENT_GITHUB_API", "http://github.example.org/api/v3")
    with pytest.raises(
        ValueError,
        match=r"Invalid initial configuration for GitHub API address \(AGENT_GITHUB_API\)",
    ):
        settings.initial_settings()


def test_what_an_operator_reads_names_no_one_deployment():
    """Labels, descriptions and hints describe the product, not a deployment of it."""
    read = ("label", "description", "hint")
    named = [
        (definition.key, field)
        for definition in settings.SETTINGS
        for field in read
        if "freeinference" in getattr(definition, field).lower()
    ]
    assert named == []


@pytest.mark.parametrize(
    ("key", "url"),
    [
        ("gitlab_redirect_uri", "http://agents.example.org/api/v1/agent/gitlab/callback"),
    ],
)
def test_source_control_urls_their_flows_refuse_cannot_be_saved(key, url):
    """Saved, then reported as configured, then refused when a user clicks Connect."""
    with pytest.raises(ValueError, match="Invalid value for"):
        settings.encode_changes({key: url})


@pytest.mark.parametrize(
    ("key", "url"),
    [
        ("github_app_install_url", "https://github.com/apps/agent/installations/new"),
        ("gitlab_redirect_uri", "http://localhost:3001/api/v1/agent/gitlab/callback"),
    ],
)
def test_source_control_urls_their_flows_accept_can_be_saved(key, url):
    assert settings.encode_changes({key: url}) == {key: url}


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("", True),
        (settings.SETTINGS_BY_KEY["vscode_extensions"].default, True),
        ("vscodevim.vim, dracula-theme,*", True),
        ("vscodevim.vim dracula-theme", False),
        ("vscodevim.", False),
        ("a.b.c", False),
        ("a,,b", False),
        ("https://open-vsx.org", False),
    ],
)
def test_vs_code_extensions_are_named_by_publisher_and_name(value, valid):
    setting = settings.SETTINGS_BY_KEY["vscode_extensions"]
    if valid:
        assert setting.validate(value) == value
    else:
        with pytest.raises(settings.InvalidSetting):
            setting.validate(value)


def test_a_stored_install_url_the_connect_flow_refuses_reads_as_unconfigured():
    """Saved before the rule existed: setup asks for it instead of claiming it works."""
    stored = {
        **settings.initial_settings(),
        **settings.encode_changes(
            {
                "github_app_id": "12345",
                "github_app_client_id": "Iv1.client",
                "github_app_client_secret": "test-client-secret",
                "github_app_private_key": "test-private-key",
                "source_control_encryption_key": "test-user-credential-key-of-32-bytes",
            }
        ),
        "github_app_install_url": "https://example.com/apps/agent/installations/new",
    }
    view = settings.settings_response(1, stored)
    github = next(group for group in view["setup"]["groups"] if group["key"] == "github")
    assert github["configured"] is False
    assert {field["key"] for field in github["missing"]} == {"github_app_install_url"}


@pytest.mark.parametrize("key", ["site.org_url"])
@pytest.mark.parametrize(
    "url",
    [
        "https://exa mple.com",
        "https://%",
        "https://example.com/\x7fpath",
        "https://127.0.0.999",
    ],
)
def test_saved_url_validation_refuses_hosts_and_text_the_browser_cannot_use(key, url):
    with pytest.raises(ValueError, match="Invalid value for") as cause:
        settings.encode_changes({key: url})
    assert url not in str(cause.value)


@pytest.mark.parametrize(
    "url",
    [
        "http://control-plane:8000/api",
        "https://[2001:db8::1]:443/docs",
        "https://bücher.example/docs",
        "https://example.com/" + "a" * 3000,
    ],
)
def test_saved_url_validation_preserves_ip_idna_internal_and_long_urls(url):
    assert settings.encode_changes({"site.org_url": url}) == {"site.org_url": url}


async def test_relay_never_seeds_a_partial_environment(monkeypatch):
    repository = Repository()
    reads = 0

    async def main_initializes(_delay):
        nonlocal reads
        reads += 1
        repository.revision, repository.values = (
            1,
            {**settings.initial_settings(), "github_api_url": "https://main-import.example"},
        )

    monkeypatch.setattr(settings.asyncio, "sleep", main_initializes)
    await settings.initialize_settings(repository, seed=False)
    assert repository.seeds == 0
    assert reads == 1
    assert settings.text_setting("github_api_url") == "https://main-import.example"


async def test_an_existing_row_never_imports_the_environment(monkeypatch):
    """A setting the row lacks reads its default, not its environment variable."""
    repository = Repository()
    repository.revision = 4
    repository.values = {"github_api_url": "https://saved.example", "max_attempts": 3}
    monkeypatch.setenv("AGENT_GITHUB_API", "https://stale-env.example")
    monkeypatch.setenv("AGENT_PUBLIC_API_URL", "https://unsaved.example")
    await settings.initialize_settings(repository)
    assert repository.seeds == 0
    assert repository.revision == 4
    assert settings.text_setting("github_api_url") == "https://saved.example"
    assert settings.text_setting("public_api_url") == ""


def test_missing_required_setup_is_reported_without_exposing_saved_secrets(monkeypatch):
    monkeypatch.delenv("AGENT_SETTINGS_ENCRYPTION_KEY")
    encoded = settings.initial_settings()
    view = settings.settings_response(1, encoded)
    assert view["setup"]["required"] is True
    assert view["setup"]["bootstrap_missing"][0]["key"] == "AGENT_SETTINGS_ENCRYPTION_KEY"
    groups = {group["key"]: group for group in view["setup"]["groups"]}
    assert groups["sign_in"]["needs_setup"] is True
    assert groups["github"]["needs_setup"] is False
    assert {field["key"] for field in groups["sign_in"]["missing"]} == {"web_base_url"}
    monkeypatch.setenv(
        "AGENT_SETTINGS_ENCRYPTION_KEY", "test-root-key-longer-than-thirty-two-bytes"
    )
    encoded.update(settings.encode_changes({"github_app_client_secret": "test-hidden-secret"}))
    view = settings.settings_response(2, encoded)
    groups = {group["key"]: group for group in view["setup"]["groups"]}
    assert groups["github"]["needs_setup"] is True
    assert "test-hidden-secret" not in json.dumps(view)


def test_complete_required_setup_and_unused_optional_features_do_not_prompt():
    values = settings.initial_settings()
    values.update(
        settings.encode_changes(
            {
                "web_base_url": "https://agents.example",
                "control_signing_secret": "test-control-key-longer-than-thirty-two-bytes",
                "source_control_encryption_key": "test-user-credential-key-of-32-bytes",
            }
        )
    )
    assert settings.settings_response(1, values)["setup"]["required"] is False


@pytest.mark.parametrize("key", ["source_control_encryption_key"])
def test_existing_credential_encryption_keys_cannot_be_reset_or_replaced(key):
    encoded = settings.encode_changes({key: "test-encryption-key-at-least-thirty-two-bytes"})
    settings.validate_settings_update({}, encoded)
    settings.validate_settings_update(encoded, encoded)
    for change in (None, "test-replacement-key-at-least-thirty-two-bytes"):
        replacement = {**encoded, **settings.encode_changes({key: change})}
        with pytest.raises(ValueError, match="re-encrypting stored credentials"):
            settings.validate_settings_update(encoded, replacement)


def _saved_smtp() -> dict[str, Any]:
    """A mail transport saved with its password, as the editor's first save leaves it."""
    return {
        **settings.initial_settings(),
        **settings.encode_changes(
            {
                "accounts.smtp_host": "smtp.example.edu",
                "accounts.smtp_port": 587,
                "accounts.smtp_username": "mailer",
                "accounts.smtp_password": "test-smtp-password",
            }
        ),
    }


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"accounts.smtp_host": "smtp.elsewhere.example"}, "SMTP host (accounts.smtp_host)"),
        (
            {"accounts.smtp_host": "smtp.elsewhere.example", "accounts.smtp_port": 465},
            "SMTP host (accounts.smtp_host) and SMTP port (accounts.smtp_port)",
        ),
    ],
)
def test_a_saved_smtp_password_is_not_sent_to_a_new_destination_unentered(change, named):
    """It is write-only: a new host, port or security needs it entered again, or cleared."""
    stored = _saved_smtp()
    moved = {**stored, **settings.encode_changes(change)}
    with pytest.raises(settings.InvalidSetting) as refused:
        settings.validate_settings_update(stored, moved)
    assert refused.value.key == "accounts.smtp_password"
    assert f"to change {named}:" in str(refused.value)
    assert "smtp.elsewhere.example" not in str(refused.value)
    for password in ("test-smtp-password", None):
        entered = {
            **moved,
            **settings.encode_changes({"accounts.smtp_password": password}),
        }
        settings.validate_settings_update(stored, entered)


def test_an_smtp_password_never_saved_or_not_sent_elsewhere_asks_for_nothing():
    stored = _saved_smtp()
    for change in ({"accounts.smtp_username": "other"}, {"accounts.smtp_from": "a@b.example"}):
        settings.validate_settings_update(stored, {**stored, **settings.encode_changes(change)})
    unsent = {**stored, **settings.encode_changes({"accounts.smtp_password": None})}
    settings.validate_settings_update(
        unsent, {**unsent, **settings.encode_changes({"accounts.smtp_host": "smtp.new.example"})}
    )


def test_a_saved_provider_application_secret_stays_with_its_base_url():
    stored = {
        **settings.initial_settings(),
        **settings.encode_changes(
            {
                "model_sign_in.base_url": "https://models.example/v1",
                "model_sign_in.secret": "test-application-secret-of-32-bytes-or-more",
            }
        ),
    }
    moved = {
        **stored,
        **settings.encode_changes({"model_sign_in.base_url": "https://elsewhere.example/v1"}),
    }
    with pytest.raises(settings.InvalidSetting) as refused:
        settings.validate_settings_update(stored, moved)
    assert refused.value.key == "model_sign_in.secret"
    entered = {
        **moved,
        **settings.encode_changes(
            {"model_sign_in.secret": "test-application-secret-of-32-bytes-or-more"}
        ),
    }
    settings.validate_settings_update(stored, entered)


@pytest.mark.parametrize("key", ["github_app_client_secret", "github_app_private_key"])
def test_a_saved_secret_of_the_github_app_stays_with_the_api_address(key):
    """The client secret is sent there, and what the private key signs."""
    stored = {**settings.initial_settings(), **settings.encode_changes({key: "test-app-secret"})}
    address = settings.encode_changes({"github_api_url": "https://elsewhere.example"})
    with pytest.raises(settings.InvalidSetting) as refused:
        settings.validate_settings_update(stored, {**stored, **address})
    assert refused.value.key == key
    entered = settings.encode_changes({key: "test-app-secret", "github_app_id": "4436561"})
    settings.validate_settings_update(stored, {**stored, **address, **entered})


#: Every secret that is sent somewhere, with each setting that says where.
_SENT = [
    (secret, settings.SETTINGS_BY_KEY[place])
    for secret in settings.SETTINGS
    for place in secret.sent_to
]
#: Those that the deployment can give as a mounted file.
_MOUNTED = [(secret, place) for secret, place in _SENT if secret.mounted_env]
_IDS = {"argnames": ("secret", "place")}


def _pairs(pairs):
    return pytest.mark.parametrize(
        **_IDS, argvalues=pairs, ids=[f"{secret.key}-{place.key}" for secret, place in pairs]
    )


@pytest.fixture(name="mount")
def _mount(monkeypatch, tmp_path):
    """The deployment mounts a file for the secret, and gives the address ``at`` if any."""

    def mount(secret, place, *, at: Any = None) -> None:
        file = tmp_path / "mounted-secret"
        file.write_text("mounted-canary")
        monkeypatch.setenv(secret.mounted_env, str(file))
        if at is not None:
            monkeypatch.setenv(place.env, str(at))

    return mount


def _saved(**changes: Any) -> dict[str, Any]:
    stored = settings.initial_settings()
    return {**stored, **settings.encode_changes(changes)} if changes else stored


def _save(stored: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return settings.validate_settings_update(stored, {**stored, **settings.encode_changes(changes)})


def _refused(secret, stored: dict[str, Any], **changes: Any) -> str:
    """Why the save is refused, at the secret."""
    with pytest.raises(settings.InvalidSetting) as raised:
        _save(stored, **changes)
    assert raised.value.key == secret.key
    assert f"({secret.key})" in str(raised.value)
    assert "canary" not in str(raised.value)
    return str(raised.value)


@_pairs(_SENT)
def test_every_saved_secret_stays_where_it_was_entered_for(secret, place):
    stored = _saved(**{secret.key: "saved-canary-of-thirty-two-bytes"})
    moved = {place.key: another_value(place)}
    with pytest.raises(settings.InvalidSetting) as refused:
        _save(stored, **moved)
    assert refused.value.key == secret.key
    offered = f"Enter {secret.full_name} again, or clear it, to change {place.full_name}: "
    assert str(refused.value).startswith(offered)
    _save(stored, **moved, **{secret.key: "saved-canary-of-thirty-two-bytes"})
    _save(stored, **moved, **{secret.key: None})


@_pairs(_MOUNTED)
def test_a_mounted_secret_is_not_sent_to_a_new_address(secret, place, mount):
    """A change of the address needs the key entered, also where the key is a mounted file."""
    mount(secret, place)
    stored, moved = _saved(), {place.key: another_value(place)}
    enter = f"Enter {secret.full_name} again to change {place.full_name}: "
    assert _refused(secret, stored, **moved).startswith(enter)
    entered = {secret.key: "entered-canary"}
    at_the_new = _save(stored, **moved, **entered)
    # Clearing the saved one is no way out, so it is not offered.
    assert _refused(secret, _saved(**entered), **moved).startswith(enter)

    # The mounted one takes over from a saved one only where the deployment sends it.
    for cleared in (None, ""):
        keep = f"Enter {secret.full_name} to keep {place.full_name}: "
        assert _refused(secret, at_the_new, **{secret.key: cleared}).startswith(keep)
        assert place.full_name in _refused(
            secret, _saved(**entered), **{secret.key: cleared, place.key: another_value(place)}
        )
    back = _save(at_the_new, **{secret.key: None, place.key: None})
    assert not back.get(secret.key)
    _save(_saved(**entered), **{secret.key: None})


@_pairs(_MOUNTED)
def test_a_deployment_with_an_address_of_its_own_goes_on(secret, place, mount):
    """It mounts the key and an administrator saved the address, before this rule was there."""
    mount(secret, place)
    stored = _saved(**{place.key: another_value(place)})
    _save(stored, max_attempts=2)
    _save(stored, **{place.key: another_value(place), "max_attempts": 2})
    _refused(secret, stored, **{place.key: f"{another_value(place)}/v2"})
    # Back to where the deployment sends it.
    _save(stored, **{place.key: None})


@_pairs(_MOUNTED)
def test_the_address_of_the_deployment_is_the_one_of_its_environment(secret, place, mount):
    mount(secret, place, at=another_value(place))
    stored = _saved(**{secret.key: "saved-canary"})
    assert settings.saved_values(stored)[0][place.key] == another_value(place)
    _save(stored, **{secret.key: None})
    _refused(secret, stored, **{secret.key: None, place.key: None})


@_pairs(_MOUNTED)
def test_a_secret_that_no_longer_decrypts_is_not_replaced_by_the_mounted_one(secret, place, mount):
    mount(secret, place)
    stored = _saved(**{secret.key: "saved-canary", place.key: another_value(place)})
    stored[secret.key] = {"ciphertext": "broken"}
    _refused(secret, stored, **{secret.key: None})
    _save(stored, **{secret.key: "entered-canary"})


@_pairs(_MOUNTED)
@pytest.mark.parametrize("path", ["", "/dev/null"])
def test_without_a_mounted_file_there_is_no_secret_to_send(secret, place, path, monkeypatch):
    """The Compose file mounts ``/dev/null`` where there is none."""
    monkeypatch.setenv(secret.mounted_env, path)
    stored = _save(_saved(), **{place.key: another_value(place)})
    _save(_save(stored, **{secret.key: "saved-canary"}), **{secret.key: None})


def test_what_the_environment_gives_a_provider_is_declared():
    """So no secret of the deployment is used that the rule above does not know."""
    declared = {
        name for setting in settings.SETTINGS for name in (setting.env, setting.mounted_env)
    }
    assert {*_GITHUB_ENV_KEYS, *_GITLAB_ENV_KEYS} <= declared
    assert {secret.key for secret, _ in _MOUNTED} == {"github_app_private_key"}


def test_a_secret_names_only_settings_that_exist_and_the_editor_is_told():
    bound = [definition for definition in settings.SETTINGS if definition.sent_to]
    assert {definition.key for definition in bound} >= {
        "github_app_client_secret",
        "github_app_private_key",
        "accounts.smtp_password",
        "model_sign_in.secret",
    }
    for definition in bound:
        assert definition.secret
        assert set(definition.sent_to) <= set(settings.SETTINGS_BY_KEY)
    view = settings.settings_response(1, settings.initial_settings())
    definitions = {definition["key"]: definition for definition in view["definitions"]}
    assert definitions["accounts.smtp_password"]["sent_to"] == [
        "accounts.smtp_host",
        "accounts.smtp_port",
        "accounts.smtp_security",
    ]
    assert "sent_to" not in definitions["accounts.smtp_host"]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("accounts.email_provider", "smpt"),
        ("accounts.email_provider", "TENCENT_SES"),
        ("accounts.smtp_security", "startls"),
        ("accounts.smtp_security", "ssl"),
        ("accounts.smtp_security", ""),
    ],
)
def test_a_mistyped_mail_provider_or_security_is_not_saved(key, value):
    """Saved, it would stop all account mail: its reader finds no transport to use."""
    with pytest.raises(settings.InvalidSetting) as refused:
        settings.encode_changes({key: value})
    assert refused.value.key == key


@pytest.mark.parametrize(
    ("key", "value"),
    [("accounts.email_provider", "smpt"), ("accounts.smtp_security", "startls")],
)
def test_a_mistyped_mail_setting_saved_earlier_sends_nothing_until_it_is_replaced(
    caplog, key, value
):
    """The default would send account mail, and the SMTP password, in a way nobody chose."""
    ready = {
        **_saved_smtp(),
        **settings.encode_changes({"accounts.smtp_from": "no-reply@example.edu"}),
    }
    settings.apply_settings(1, ready)
    assert DeliveryMailer().configured
    stored = {**ready, key: value}
    caplog.set_level(logging.WARNING, logger=settings.__name__)

    settings.apply_settings(2, stored)

    assert not DeliveryMailer().configured
    assert settings.settings_response(2, stored)["values"][key] == value
    [logged] = _warnings(caplog)
    assert key in logged and value not in logged
    # Another setting still saves, and the default repairs this one.
    settings.validate_settings_update(
        stored, {**stored, **settings.encode_changes({"max_attempts": 3})}
    )
    entered = settings.encode_changes({key: None, "accounts.smtp_password": "test-smtp-password"})
    settings.validate_settings_update(stored, {**stored, **entered})
    settings.apply_settings(3, {**stored, **entered})
    assert DeliveryMailer().configured


@pytest.mark.parametrize(
    ("key", "value", "meant"),
    [
        ("accounts.email_provider", " tencent_ses ", "tencent_ses"),
        ("accounts.email_provider", "", "smtp"),
        ("accounts.smtp_security", "TLS", "tls"),
        ("accounts.smtp_security", "None", "none"),
        ("accounts.smtp_security", "", "starttls"),
    ],
)
def test_a_saved_mail_setting_its_reader_took_stays_in_use(caplog, key, value, meant):
    stored = {**_saved_smtp(), key: value}
    caplog.set_level(logging.WARNING, logger=settings.__name__)
    settings.apply_settings(1, stored)
    assert settings.text_setting(key) == meant
    assert _warnings(caplog) == []
    # Saving it as the choice it stands for moves the SMTP password nowhere.
    settings.validate_settings_update(stored, {**stored, **settings.encode_changes({key: meant})})


@pytest.mark.parametrize(
    "definition",
    [definition for definition in settings.SETTINGS if definition.choices],
    ids=lambda definition: definition.key,
)
def test_a_saved_choice_may_differ_in_case_and_space_but_a_new_one_may_not(definition):
    assert definition.validate("", saved=True) == definition.default
    for choice in definition.choices:
        for text in (f" {choice} ", choice.swapcase()):
            assert definition.validate(text, saved=True) == choice
            with pytest.raises(settings.InvalidSetting):
                definition.validate(text)


def test_a_first_start_takes_a_mail_setting_in_any_case_and_refuses_a_mistyped_one(monkeypatch):
    monkeypatch.setenv("AGENT_SMTP_SECURITY", "TLS")
    assert settings.initial_settings()["accounts.smtp_security"] == "tls"
    monkeypatch.setenv("AGENT_SMTP_SECURITY", "startls")
    with pytest.raises(
        ValueError, match=r"Invalid initial configuration for SMTP security \(AGENT_SMTP_SECURITY\)"
    ):
        settings.initial_settings()


async def test_public_site_settings_expose_only_display_allowlist():
    settings.apply_settings(
        1,
        {
            **settings.initial_settings(),
            "site.app_name": "Configured app",
            "site.docs_url": "https://docs.example.com/agents/",
            "site.contact_url": "mailto:support@example.com",
        },
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        response = await client.get("/v1/agent/site-config")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    view = response.json()
    assert set(view) == {"branding", "content"}
    # The deployment's site files, not settings; none are mounted here.
    assert view["content"] == {"sourceUrl": "", "team": []}
    assert set(view["branding"]) == {
        "appName",
        "orgName",
        "orgUrl",
        "statusUrl",
        "docsUrl",
        "contactUrl",
    }
    assert view["branding"]["appName"] == "Configured app"
    assert view["branding"]["docsUrl"] == "https://docs.example.com/agents/"
    assert view["branding"]["contactUrl"] == "mailto:support@example.com"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_mcp_app()), base_url="http://relay"
    ) as client:
        assert (await client.get("/v1/agent/site-config")).status_code == 404


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/support",
        "MAILTO:Help.Desk+agents@sub.example.org",
    ],
)
def test_contact_link_is_a_page_or_one_mail_address(value):
    assert settings.encode_changes({"site.contact_url": value})


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(1)",
        "mailto:support@example.com?subject=Hi",
        "mailto:a@example.com,b@example.com",
        "mailto:support@example.com\nBcc:x@example.com",
    ],
)
def test_contact_link_refuses_anything_else(value):
    with pytest.raises(ValueError):
        settings.encode_changes({"site.contact_url": value})


async def test_a_short_admin_token_still_loads_and_warns(monkeypatch, caplog):
    """Refusing the recovery credential would lock a deployment out of the page that replaces it."""
    monkeypatch.setenv("ADMIN_TOKEN", "short-admin-token")
    repository = Repository()
    with caplog.at_level("WARNING", logger="cloud_agent.settings"):
        await settings.initialize_settings(repository)
    # The saved row is decoded again on every synchronization.
    settings.apply_settings(repository.revision + 1, repository.values)
    warned = {
        getattr(record, "credential", None)
        for record in caplog.records
        if getattr(record, "event", None) == "agent_weak_credential"
    }
    assert warned == {"ADMIN_TOKEN"}
    assert "short-admin-token" not in caplog.text


async def test_credentials_at_the_floor_are_not_reported(monkeypatch, caplog):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "c" * 32)
    monkeypatch.setenv("ADMIN_TOKEN", "a" * 32)
    with caplog.at_level("WARNING", logger="cloud_agent.settings"):
        await settings.initialize_settings(Repository())
    assert settings.weak_credentials() == []
    assert "agent_weak_credential" not in caplog.text
