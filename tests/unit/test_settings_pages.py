"""Each setting is declared once, on the page that shows it, and nothing keeps facts about it apart."""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from tests.support.services import use_services
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.app import create_app
from cloud_agent.domain.configuration import CurrentDocument
from cloud_agent.schemas.configuration import lease_groups, server_groups, settings_pages
from cloud_agent.setting_definition import Setting, SettingGroup
from cloud_agent.settings import SettingsEncryptionError
from cloud_agent.settings_pages import SETTINGS_PAGES
from cloud_agent.settings_pages.lease import LEASE_GROUPS
from cloud_agent.settings_pages.server import SERVER_GROUPS
from cloud_agent.storage._sql.archive_document import ArchiveDocument
from cloud_agent.storage._sql.documents import ACTIVE_HOST
from cloud_agent_shared.host_settings import HOST_SETTINGS, validate_admin_change

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "apps/backend"
WEB = REPO / "apps/frontend/src"

GROUPS: list[SettingGroup] = [group for page in SETTINGS_PAGES for group in page.groups]
PLACED = [setting for group in GROUPS for setting in group.settings]
#: With those of one server and of a lease, which are on the page of the server.
ALL_GROUPS = [*GROUPS, *SERVER_GROUPS, *LEASE_GROUPS]
ALL_SETTINGS = [setting for group in ALL_GROUPS for setting in group.settings]

#: The declarations themselves, which do not count as readers.
DECLARED_IN = {
    BACKEND / "cloud_agent_shared/host_settings.py",
    *(BACKEND / "cloud_agent/settings_pages").glob("*.py"),
}
#: Modules of ``domain/`` that declare a group by constants such as ``KEY_NAME``, which they and
#: the flow of the same name in ``application/`` read.
GROUPS_BY_CONSTANTS = ("model_sign_in", "sign_in_provider")
#: What keys begin with that their reader completes: ``f"accounts.tencent_ses_template_{kind}"``.
COMPLETED_KEYS = ("accounts.tencent_ses_template_", "subscription.")

#: Texts that take anything, looked through by hand: no reader compares one with fixed words, so a
#: mistyped value is wrong but never silently another choice. A text with fixed words has ``choices``.
FREE_TEXTS = {
    "accounts.smtp_from",
    "accounts.smtp_host",
    "accounts.smtp_username",
    "accounts.tencent_ses_from_email",
    "accounts.tencent_ses_from_name",
    "accounts.tencent_sms_app_id",
    "accounts.tencent_sms_region",
    "accounts.tencent_sms_sign_name",
    "accounts.tencent_sms_template_id",
    "accounts.terms_text",
    "accounts.turnstile_site_key",
    "github_app_client_id",
    "github_app_id",
    "github_coauthor",
    "gitlab_client_id",
    "mcp_github_client_id",
    "repo_allowlist",
    "sandbox_manager_url_allowed_hosts",
    "site.app_name",
    "site.org_name",
}

#: Web modules that name a setting by its key, other than for a link to it (``settingHref('key')``).
#: What a page shows of a setting is declared with it, so this list only shrinks, but for the line
#: that All settings says of each page and a form that saves one setting by itself.
WEB_MODULES_NAMING_SETTINGS = {
    "app/(agents)/admin/overview/security.ts",
    "app/(agents)/admin/servers/add/createEncryptionKey.ts",
    "app/(agents)/admin/settings/GitHubAppRow.tsx",
    "app/(agents)/admin/settings/github-app/page.tsx",
    "app/(agents)/admin/settings/servers/FirstKey.tsx",
    "app/(agents)/admin/settings/servers/parts.tsx",
    "app/(agents)/admin/settings/subjects.ts",
    "app/(agents)/admin/settings/summaries.ts",
    "app/(agents)/admin/settings/webAppUrl.ts",
    "components/AboutDialog.tsx",
    "components/ProjectCredit.tsx",
    "components/features/auth/SiteAddressStep.tsx",
    "config/site.ts",
}


#: The published pages, which the web app's tests draw every setting from.
WEB_PAGES = WEB / "test/settingsPages.json"
#: The same for what the page of one server shows.
WEB_SERVER_SETTINGS = WEB / "test/serverSettings.json"


@cache
def _backend_sources() -> dict[Path, ast.Module]:
    return {
        path: ast.parse(path.read_text(encoding="utf-8"))
        for path in BACKEND.rglob("*.py")
        if "migrations" not in path.relative_to(BACKEND).parts
    }


def test_the_web_app_tests_the_published_pages() -> None:
    published = [page.model_dump(mode="json", exclude_none=True) for page in settings_pages()]
    assert json.loads(WEB_PAGES.read_text(encoding="utf-8")) == published, (
        f"Write settings_pages() to {WEB_PAGES.relative_to(REPO)} again"
    )


def test_the_web_app_tests_the_published_settings_of_a_server() -> None:
    published = {
        document: [group.model_dump(mode="json", exclude_none=True) for group in groups]
        for document, groups in (("server", server_groups()), ("lease", lease_groups()))
    }
    assert json.loads(WEB_SERVER_SETTINGS.read_text(encoding="utf-8")) == published, (
        f"Write server_groups() and lease_groups() to {WEB_SERVER_SETTINGS.relative_to(REPO)} again"
    )


def test_every_setting_has_one_place() -> None:
    placed = Counter((setting.document, setting.key) for setting in PLACED)
    assert [name for name, times in placed.items() if times > 1] == []
    # The settings of every server are declared apart, so one may be left without a place.
    assert {key for document, key in placed if document == "sandbox-archive"} == set(
        ArchiveDocument.unset
    ) | set(ArchiveDocument.secrets)
    assert {key for document, key in placed if document == "servers"} == {
        ACTIVE_HOST,
        *(setting.key for setting in HOST_SETTINGS),
    }
    assert [setting for setting in PLACED if setting.document == "application"] == list(
        settings.SETTINGS
    )
    environment = Counter(setting.env for setting in PLACED if setting.env)
    assert [name for name, times in environment.items() if times > 1] == []


def test_the_pages_are_named_once_and_follow_their_sections() -> None:
    assert [page.key for page in SETTINGS_PAGES] == [
        "general",
        "sign-in",
        "messages",
        "tasks",
        "models",
        "integrations",
        "sandboxes",
        "servers",
        "auto-scaling",
        "security",
        "alerts",
    ]
    sections = list(dict.fromkeys(page.section for page in SETTINGS_PAGES))
    assert sections == ["Service", "Work", "Infrastructure", "Administration"]
    assert [page.section for page in SETTINGS_PAGES] == sorted(
        (page.section for page in SETTINGS_PAGES), key=sections.index
    )


def test_groups_of_one_title_follow_each_other_and_only_their_conditions_differ() -> None:
    for page in SETTINGS_PAGES:
        titles = [group.title for group in page.groups]
        together = [title for at, title in enumerate(titles) if titles[at - 1 : at] != [title]]
        assert len(together) == len(set(together)), page.key
        for group, following in zip(page.groups, page.groups[1:], strict=False):
            if group.title == following.title:
                assert group.advanced == following.advanced, group.title
                assert group.when != following.when, group.title


def test_a_condition_names_a_setting_and_a_value_it_can_have() -> None:
    placed = {(setting.document, setting.key): setting for setting in ALL_SETTINGS}
    for group in ALL_GROUPS:
        for alternative in group.when:
            [document] = {setting.document for setting in group.settings}
            assert alternative, group.title
            for key, value in alternative.items():
                governor = placed[document, key]
                assert isinstance(governor, Setting)
                assert governor.validate(value) == value
                # A text with any value would need this very one typed.
                assert governor.kind == "boolean" or governor.choices, key


def test_every_default_obeys_its_own_rules_and_every_pair() -> None:
    for setting in ALL_SETTINGS:
        if isinstance(setting, Setting) and not setting.unset:
            assert setting.validate(setting.default) == setting.default
    for setting in HOST_SETTINGS:
        assert setting.accepts(setting.default)
    settings._validate_relations({setting.key: setting.default for setting in settings.SETTINGS})
    for page in SETTINGS_PAGES:
        on_page = {setting.key for group in page.groups for setting in group.settings}
        for pair in page.ordered:
            assert {pair.smaller, pair.larger} <= on_page


def test_the_words_of_a_setting_fit_its_kind() -> None:
    for setting in ALL_SETTINGS:
        number = not isinstance(setting, Setting) or setting.kind in {"integer", "number"}
        if setting.unit or setting.zero:
            assert number, setting.key
        if setting.zero:
            assert setting.minimum == 0, setting.key
        consequence = setting.consequence
        if consequence:
            assert (consequence.to is None) != (consequence.when is None), setting.key
            assert bool(consequence.text) != bool(consequence.count), setting.key
            assert consequence.when != "lowered" or number, setting.key
            assert consequence.when != "set" or not number, setting.key
            if consequence.to is not None:
                assert setting.validate(consequence.to) == consequence.to
        if isinstance(setting, Setting) and setting.on_choice:
            assert setting.on_choice.keys() <= setting.choices.keys() and not consequence
        if isinstance(setting, Setting) and (setting.comma_separated or setting.multiline):
            assert setting.kind == "string" and not setting.choices and not setting.secret
        if isinstance(setting, Setting) and setting.ordered:
            assert setting.comma_separated, setting.key
        if isinstance(setting, Setting) and setting.entries:
            assert setting.comma_separated, setting.key
        if isinstance(setting, Setting) and setting.when_empty:
            assert setting.default == "" and not setting.secret, setting.key


def test_an_address_that_saved_credentials_go_to_says_how_many() -> None:
    """They are no settings, so nobody has to enter them again as ``sent_to`` asks of a secret."""
    counted = {
        setting.key: setting.consequence.count
        for setting in PLACED
        if setting.consequence and setting.consequence.when == "set"
    }
    assert counted == {
        "compute.cloudlab_api_url": "cloudlab_accounts",
        "github_api_url": "github_tokens",
    }


def test_the_archive_bucket_says_that_it_is_set_once() -> None:
    [bucket] = [one for one in PLACED if (one.document, one.key) == ("sandbox-archive", "bucket")]
    assert "Cannot be changed once one is stored there." in bucket.description


def test_a_name_says_no_unit_and_an_old_one_finds_its_setting() -> None:
    placed = [
        setting for page in SETTINGS_PAGES for group in page.groups for setting in group.settings
    ]
    names = {setting.label.lower() for setting in placed}
    for setting in placed:
        assert not setting.label.endswith(")"), f"{setting.key}: give it a unit instead"
        # A search for the old name must open this setting, not one that is called so now.
        assert setting.former_label.lower() not in names, setting.key


def _refusals_at_first_start(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """What stops a first start for each environment variable, with that variable."""
    texts = []
    for setting in settings.SETTINGS:
        if not setting.env or setting.key == "log_format":  # Any other format is read as text.
            continue
        # Too long for every text, and no number, switch or choice; then too short for a key.
        for value in ("x" * 200_000, "x") if setting.minimum_bytes else ("x" * 200_000,):
            with monkeypatch.context() as patched:
                patched.setenv(setting.env, value)
                with pytest.raises(ValueError) as refused:
                    settings.initial_settings()
            texts.append((setting.env, str(refused.value)))
    return texts


def _refusals_of_saved_values() -> list[tuple[str, str]]:
    """What is said of each setting's value that cannot be used or saved, with its key."""
    texts = []
    for setting in settings.SETTINGS:
        problems: dict[str, str] = {}
        settings._decode({setting.key: []}, problems)
        texts += problems.items()
        for unreadable in ("as entered", {"ciphertext": "not one"}) if setting.secret else ():
            with pytest.raises((ValueError, SettingsEncryptionError)) as refused:
                settings._decode({setting.key: unreadable}, {})
            texts.append((setting.key, str(refused.value)))
    for host_setting in HOST_SETTINGS:
        with pytest.raises(ValueError) as refused:
            validate_admin_change({host_setting.key: -1})
        texts.append((host_setting.key, str(refused.value)))
    for setting in PLACED:
        if isinstance(setting, Setting) and setting.document != "application":
            with pytest.raises(ValueError) as refused:
                setting.validate([])
            texts.append((setting.key, str(refused.value)))
    return texts


def test_a_refusal_says_which_setting_it_is_about(monkeypatch: pytest.MonkeyPatch) -> None:
    """Names repeat: GitHub's, GitLab's and an own provider's each have an OAuth client secret."""
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "k" * 40)
    texts = [*_refusals_at_first_start(monkeypatch), *_refusals_of_saved_values()]
    assert {name for name, _ in texts} >= {setting.key for setting in PLACED} | {
        setting.env for setting in settings.SETTINGS if setting.env
    } - {"AGENT_LOG_FORMAT"}
    assert [text for name, text in texts if f"({name})" not in text] == []
    assert [text for text, times in Counter(text for _, text in texts).items() if times > 1] == []


def test_a_text_takes_anything_only_after_a_review() -> None:
    free = {
        setting.key
        for setting in settings.SETTINGS
        if setting.kind == "string"
        and not (
            setting.choices or setting.url or setting.check or setting.saved_as or setting.secret
        )
    }
    assert free == FREE_TEXTS


def test_every_setting_is_read_outside_its_declaration() -> None:
    texts, begun = set(), set()
    for path, module in _backend_sources().items():
        if path in DECLARED_IN:
            continue
        for node in ast.walk(module):
            if isinstance(node, ast.JoinedStr) and isinstance(node.values[0], ast.Constant):
                begun.add(node.values[0].value)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                texts.add(node.value)
    assert set(COMPLETED_KEYS) <= begun
    unread = [
        setting.key
        for setting in PLACED
        # Those of the compute forms are read through their models, see test_compute_forms.py.
        if setting.document not in ("compute", "autoscaling")
        and setting.key not in texts
        and setting.env not in texts
        and not setting.key.startswith(COMPLETED_KEYS)
    ]
    for name in GROUPS_BY_CONSTANTS:
        control = BACKEND / "cloud_agent"
        flow = next((control / "application").rglob(f"{name}.py"))
        paths = [control / "domain" / f"{name}.py", flow]
        used = Counter(re.findall(r"\bKEY_\w+", "".join(path.read_text("utf-8") for path in paths)))
        # Its value and its declaration are two uses.
        unread += [f"{name}.{key}" for key, times in used.items() if times <= 2]
    assert unread == []


_SQL_ON_SETTINGS = re.compile(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+agent_settings\b")
#: The save, and the directory scan, which compares the saved registry address inside its own
#: transaction.
_SETTINGS_SQL = {
    "cloud_agent/storage/_sql/documents.py",
    "cloud_agent/storage/repositories/settings.py",
    "cloud_agent/storage/repositories/mcp_catalog.py",
}


def test_only_the_settings_store_knows_the_saved_row() -> None:
    """A reader of the row itself misses defaults, decryption and what a later release renames."""
    found = {
        path.relative_to(BACKEND).as_posix()
        for path in _backend_sources()
        if _SQL_ON_SETTINGS.search(path.read_text(encoding="utf-8"))
    }
    assert found == _SETTINGS_SQL


def _settings_named_in(source: str) -> set[str]:
    # An address of a setting is no use of it.
    link = r"\b(?:settingHref\(|subjectHref\(\s*'[a-z-]+',)\s*'[a-z0-9_.]+'\s*,?\s*\)"
    others = re.sub(link, "", source)
    # The keys of the archive and of auto-scaling are ordinary words, such as "enabled".
    keys = {
        setting.key
        for setting in PLACED
        if setting.document not in ("sandbox-archive", "autoscaling")
    }
    return keys & set(re.findall(r"""['"`]([a-z0-9_.]+)['"`]""", others))


def test_the_web_app_names_no_setting_outside_the_list() -> None:
    naming = {
        path.relative_to(WEB).as_posix()
        for path in WEB.rglob("*.ts*")
        if not re.search(r"/src/test/|\.test\.|TestFixtures\.|/generated\.ts$", path.as_posix())
        and _settings_named_in(path.read_text("utf-8"))
    }
    assert sorted(naming - WEB_MODULES_NAMING_SETTINGS) == [], "declare it with the setting instead"
    assert sorted(WEB_MODULES_NAMING_SETTINGS - naming) == [], "remove these from the list"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("ADMIN_TOKEN", "settings-pages-admin-token")
    app = create_app()
    current = [
        CurrentDocument("application", 1, settings.initial_settings(), {}),
        CurrentDocument("servers", 0, {}, {}),
        CurrentDocument("sandbox-archive", 0, {}, {}),
        CurrentDocument("compute", 0, {}, {}),
        CurrentDocument("autoscaling", 0, {}, {}),
    ]
    configuration = SimpleNamespace(read=AsyncMock(return_value=(current, [])))
    use_services(app, storage=partial_storage(configuration=configuration))
    return TestClient(app)


def test_the_published_pages_say_all_that_is_declared(client: TestClient) -> None:
    answer = client.get(
        "/admin/agent/configuration",
        headers={"Authorization": "Bearer settings-pages-admin-token"},
    )
    assert answer.status_code == 200
    assert answer.headers["cache-control"] == "no-store"
    pages = answer.json()["pages"]
    documents = answer.json()["documents"]
    assert [
        (page["key"], group["title"], setting["document"], setting["key"])
        for page in pages
        for group in page["groups"]
        for setting in group["settings"]
    ] == [
        (page.key, group.title, setting.document, setting.key)
        for page in SETTINGS_PAGES
        for group in page.groups
        for setting in group.settings
    ]
    assert {
        (name, key) for name, document in documents.items() for key in document["settings"]
    } == {(setting.document, setting.key) for setting in PLACED}
    published = {
        setting["key"]: setting
        for page in pages
        for group in page["groups"]
        for setting in group["settings"]
    }
    # Everything today's answer says of a setting, but for the tab it is on.
    for setting in settings.SETTINGS:
        today = setting.definition()
        entry = published[setting.key]
        assert [choice["value"] for choice in entry.get("choices", [])] == today.pop("choices", [])
        assert entry.get("description", "") == today.pop("description")
        assert today.items() <= entry.items(), setting.key
    assert published["turns.max_running_per_user"]["zero"] == "No limit"
    assert published["accounts.email_provider"]["choices"][1] == {
        "value": "tencent_ses",
        "label": "Tencent SES",
    }
    assert published["sandbox_memory_mib"]["consequence"] == {
        "text": "Turns that need more memory are stopped.",
        "when": "lowered",
    }
    assert published["compute.cloudlab_api_url"]["consequence"] == {
        "when": "set",
        "count": "cloudlab_accounts",
    }
    assert {
        (key, setting["not_above"]) for key, setting in published.items() if "not_above" in setting
    } == {(pair.smaller, pair.larger) for page in SETTINGS_PAGES for pair in page.ordered}
    assert published["cloudlab.node_types"]["ordered"]
    assert not published["server_setup.protected_cidrs"]["ordered"]
    # The two terminal limits that close what is open.
    assert {
        key: published[key]["consequence"] for key in ("terminal_idle_ttl_s", "terminal_hard_ttl_s")
    } == {
        "terminal_idle_ttl_s": {
            "text": "Open terminals that have been idle for longer are closed.",
            "when": "lowered",
        },
        "terminal_hard_ttl_s": {
            "text": "Open terminals that are older are closed.",
            "when": "lowered",
        },
    }
    assert "unit" not in published["shared_resident_capacity"]


def test_the_settings_that_cost_money_are_marked() -> None:
    of_new_servers = {
        "cloudlab.duration",
        "cloudlab.node_types",
        "chameleon.duration",
        "chameleon.node_types",
        "chameleon.flavor",
    }
    of_the_pool = {
        "enabled",
        "provider_id",
        "connection_id",
        "min_hosts",
        "max_hosts",
        "scale_down_enabled",
        "scale_up_sustain_seconds",
        "scale_down_idle_seconds",
        "cooldown_seconds",
        "renewal_policy.enabled",
        "renewal_policy.extend_to_horizon_seconds",
    }
    marked = {
        (setting.document, setting.key)
        for page in settings_pages()
        for group in page.groups
        for setting in group.settings
        if setting.costs
    }
    assert marked == {
        *(("compute", key) for key in of_new_servers),
        *(("autoscaling", key) for key in of_new_servers | of_the_pool),
    }


def test_only_an_administrator_reads_the_pages(client: TestClient) -> None:
    assert client.get("/admin/agent/configuration").status_code == 401
