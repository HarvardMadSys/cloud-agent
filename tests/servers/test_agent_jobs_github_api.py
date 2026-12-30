"""GitHub connection and repository route behavior."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import (
    UTC,
    datetime,
    timedelta,
)
from typing import (
    TYPE_CHECKING,
    Any,
)

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
import pytest
from httpx import (
    ASGITransport,
    AsyncClient,
)
from tests.support.fake_storage import (
    _OWNER,
    FakeStorage,
)
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _build_app,
    _claim_body,
    _create_job,
    _create_job_raw,
    client,
    store,
)
from tests.support.owners import on_connection
from tests.support.services import use_services

if TYPE_CHECKING:
    from fastapi import (
        FastAPI,
    )

pytestmark = pytest.mark.asyncio


class _FakeGitHubApp:
    """Stands in for the App: a user token maps to installations, which cover repos."""

    api_address = "https://api.github.com"

    def __init__(
        self,
        installations,
        repos_by_installation,
        *,
        exchange_fails=False,
        login="octocat",
        pushable=None,
    ):
        from cloud_agent.source_control.repository_listings import RepositoryListings
        from cloud_agent.source_control.source_control import SourceControlCipher

        self.listings = RepositoryListings()
        self.installations = installations
        self.repos = repos_by_installation
        self.pushable = pushable
        self.exchange_fails = exchange_fails
        self.login = login
        self.exchanged: list[str] = []
        self.listed_with: list[str] = []
        self.revoked: list[str] = []
        self.refused_tokens: set[str] = set()
        self.forgotten: list[str] = []
        #: The installations GitHub does not answer for.
        self.unreachable: set[int] = set()
        self.cipher = SourceControlCipher("test-source-control-key")

    async def exchange_user_code(self, code: str) -> Any:
        from cloud_agent.source_control.github_app import UserTokens

        if self.exchange_fails:
            raise RuntimeError("GitHub refused the code exchange")
        self.exchanged.append(code)
        return UserTokens(
            access_token=f"user-token-for-{code}",
            access_expires_at=datetime.now(UTC) + timedelta(hours=8),
            refresh_token=f"refresh-for-{code}",
            refresh_expires_at=datetime.now(UTC) + timedelta(days=180),
        )

    async def user_profile(self, user_token: str) -> dict[str, Any]:
        assert user_token.startswith("user-token-for-"), "the profile is the token's own"
        return {"id": 583231, "login": self.login}

    async def writable_repositories_for_user(self, user_token: str, installation_id: int):
        from cloud_agent.source_control.github_app import (
            GitHubAppError,
            UserAuthorizationRevoked,
        )

        if user_token in self.refused_tokens:
            raise UserAuthorizationRevoked("GitHub refused the user's token")
        if installation_id in self.unreachable:
            raise GitHubAppError("could not list repositories (503)", status=503)
        self.listed_with.append(user_token)
        if self.pushable is not None:
            return list(self.pushable.get(installation_id, []))
        return list(self.repos.get(installation_id, []))

    async def installation_id_for(self, repo: str, *, fresh: bool = False) -> int:
        from cloud_agent.source_control.github_app import AppNotInstalled

        for installation_id, names in self.repos.items():
            if any(name.casefold() == repo.casefold() for name in names):
                return installation_id
        raise AppNotInstalled(f"the App does not cover {repo}")

    async def user_can_push_repository(self, user_token: str, repo: str) -> bool:
        """GitHub's answer for one repository, asked as the user: the same as its listing."""
        installation_id = await self.installation_id_for(repo)
        names = await self.writable_repositories_for_user(user_token, installation_id)
        return any(name.casefold() == repo.casefold() for name in names)

    # The fake answers fresh every time; the minute-long memory is the real
    # class's, and tested there.
    def cached_user_repositories(self, user_id, installation_ids):
        return None

    def cached_user_listing(self, user_id, installation_ids):
        return None

    def remember_user_repositories(self, user_id, installation_ids, repositories, withheld=()):
        pass

    def cached_user_installation_repositories(self, user_id, installation_id):
        return None

    def remember_user_installation_repositories(self, user_id, installation_id, repositories):
        pass

    def recently_verified_repository(self, user_id, installation_ids, repo):
        return False

    def remember_verified_repository(self, user_id, installation_ids, repo):
        pass

    def cached_moved_repository(self, user_id, installation_ids, repo):
        return None

    def cached_user_repository_permission(self, user_id, installation_id, repo):
        return None

    def remember_user_repository_permission(self, user_id, installation_id, repo, allowed):
        pass

    def retry_listing(self, user_id):
        self.listings.retry(user_id)

    def forget_user(self, user_id):
        self.forgotten.append(user_id)

    async def revoke_user_authorization(self, access_token: str) -> None:
        self.revoked.append(access_token)

    user_authorization_configured = True

    def user_authorization_url(self, state: str) -> str:
        return f"https://github.test/login/oauth/authorize?state={state}"

    async def installations_for_user(self, user_token: str) -> list[dict[str, Any]]:
        return self.installations

    async def reached_installations(self, user_token: str) -> Any:
        from cloud_agent.source_control.github_app import ReachedInstallations

        return ReachedInstallations({}, None)

    async def token_for(self, repo: str, **kwargs: Any) -> str:
        return "ghs_x"

    async def require_commit_on_branch(
        self, repo: str, sha: str, *, branch: str | None = None
    ) -> str:
        """Every base is on its branch unless a test says otherwise."""
        return branch or "main"


def _watch_turns(monkeypatch) -> list[str]:
    """The names of the tasks that came to change a connection, as each starts to wait."""
    from cloud_agent.api import source_control

    came: list[str] = []
    in_turn = source_control._in_turn

    async def watched(*args: Any, **kwargs: Any) -> Any:
        task = asyncio.current_task()
        came.append(task.get_name() if task is not None else "unknown")
        return await in_turn(*args, **kwargs)

    monkeypatch.setattr(source_control, "_in_turn", watched)
    return came


def _store_with_grants(store: FakeStorage) -> FakeStorage:
    """Give the fake store the grant surface the router uses."""
    store.grants = {}
    store.consumed_oauth_states = set()

    async def record_repo_grant(*, user_id, installation_id, account_login=None):
        store.grants.setdefault(user_id, {})[installation_id] = account_login

    async def list_repo_grants(*, user_id):
        return [
            {"installation_id": iid, "account_login": login}
            for iid, login in store.grants.get(user_id, {}).items()
        ]

    async def revoke_repo_grant(*, user_id, installation_id):
        return store.grants.get(user_id, {}).pop(installation_id, "missing") != "missing"

    async def consume_oauth_state(*, state_hash, user_id, provider):
        assert user_id == "user-owner"
        assert provider == "github"
        if state_hash in store.consumed_oauth_states:
            return None
        store.consumed_oauth_states.add(state_hash)
        return {"code_verifier_ciphertext": None}

    store.saved_oauth_states = set()

    async def mark_oauth_state_saved(*, state_hash, user_id, provider):
        store.saved_oauth_states.add((state_hash, user_id, provider))

    async def oauth_state_saved(*, state_hash, user_id, provider):
        return (state_hash, user_id, provider) in store.saved_oauth_states

    store.mark_oauth_state_saved = mark_oauth_state_saved
    store.oauth_state_saved = oauth_state_saved
    store.issued_oauth_states = []

    async def create_oauth_state(**kwargs):
        store.issued_oauth_states.append(kwargs)

    store.github_accounts = {}
    store.github_account_locks = {}

    @asynccontextmanager
    async def try_serialize_github_account(*, user_id):
        lock = store.github_account_locks.setdefault(user_id, asyncio.Lock())
        if lock.locked():
            yield None
            return
        async with lock:
            yield store

    store.try_serialize_github_account = try_serialize_github_account

    async def connect_github_account(
        *,
        user_id,
        github_user_id,
        login,
        installations,
        connected_to,
        access_token_ciphertext=None,
        access_expires_at=None,
        refresh_token_ciphertext=None,
        refresh_expires_at=None,
    ):
        previous = store.github_accounts.get(user_id)
        refresh_generation = 0 if previous is None else previous["refresh_generation"] + 1
        store.github_accounts[user_id] = {
            "github_user_id": github_user_id,
            "login": login,
            "access_token_ciphertext": access_token_ciphertext,
            "access_expires_at": access_expires_at,
            "refresh_token_ciphertext": refresh_token_ciphertext,
            "refresh_expires_at": refresh_expires_at,
            "refresh_generation": refresh_generation,
            "connected_to": connected_to,
        }
        store.grants[user_id] = {
            item["installation_id"]: item.get("account_login") for item in installations
        }

    async def get_github_account(*, user_id):
        account = store.github_accounts.get(user_id)
        return dict(account) if account else None

    async def claim_github_token_refresh(*, user_id, lease_seconds, margin_seconds):
        return None

    async def store_github_tokens(**kwargs):
        return False

    async def clear_github_tokens(*, user_id, access_token_ciphertext):
        account = store.github_accounts.get(user_id)
        if not account or account.get("access_token_ciphertext") != access_token_ciphertext:
            return False
        account.update(access_token_ciphertext=None, refresh_token_ciphertext=None)
        return True

    async def disconnect_github_account(*, user_id):
        account = store.github_accounts.pop(user_id, None)
        if account is None:
            return None
        store.grants.pop(user_id, None)
        return dict(account)

    store.record_repo_grant = record_repo_grant
    store.list_repo_grants = list_repo_grants
    store.revoke_repo_grant = revoke_repo_grant
    store.consume_oauth_state = consume_oauth_state
    store.create_oauth_state = create_oauth_state
    store.connect_github_account = connect_github_account
    store.get_github_account = get_github_account
    store.claim_github_token_refresh = claim_github_token_refresh
    store.store_github_tokens = store_github_tokens
    store.clear_github_tokens = clear_github_tokens
    store.disconnect_github_account = disconnect_github_account
    return store


async def test_connecting_records_only_what_github_attests(store: FakeStorage, monkeypatch):
    """The entitlement must come from GitHub's answer, not the browser's claim."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    from cloud_agent.api.deps import get_agent_app_credentials, get_github_app_state
    from cloud_agent.source_control.source_control_runtime import GitHubAppState

    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme"}],
        repos_by_installation={77: ["acme/service", "acme/web"]},
    )
    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    # The config and disconnect routes answer while the App is unavailable,
    # so they read it through the lenient dependency.
    app.dependency_overrides[get_github_app_state] = lambda: GitHubAppState(
        credentials=app_creds, load_status="ready"
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        connected = await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        config = await client.get("/v1/agent/config")

    assert connected.status_code == 200
    assert app_creds.exchanged == ["abc123"], "the code must be exchanged, not trusted"
    assert connected.json()["connections"][0]["installation_id"] == 77
    # The picker now offers what this user actually connected.
    assert config.json()["repos"] == ["acme/service", "acme/web"]
    assert config.json()["github_connected"] is True


async def test_a_connected_user_may_run_only_their_own_repos(store: FakeStorage, monkeypatch):
    """Connecting one owner must not entitle someone else's repository."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    from cloud_agent.api.deps import get_agent_app_credentials

    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme"}],
        repos_by_installation={77: ["acme/service"]},
    )
    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        mine = await client.post(
            "/v1/agent/jobs",
            json=on_connection({"repo": "acme/service", "task_prompt": "fix it", "model": "m"}),
        )
        theirs = await client.post(
            "/v1/agent/jobs",
            json=on_connection(
                {"repo": "someone-else/private", "task_prompt": "exfiltrate", "model": "m"}
            ),
        )

    assert mine.status_code == 201
    assert theirs.status_code == 403
    assert "connected" in theirs.text


async def test_a_failed_exchange_grants_nothing(store: FakeStorage, monkeypatch):
    """A code that does not verify must leave the user with no entitlement."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    from cloud_agent.api.deps import get_agent_app_credentials, get_github_app_state
    from cloud_agent.source_control.source_control_runtime import GitHubAppState

    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme"}],
        repos_by_installation={77: ["acme/service"]},
        exchange_fails=True,
    )
    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    # The config and disconnect routes answer while the App is unavailable,
    # so they read it through the lenient dependency.
    app.dependency_overrides[get_github_app_state] = lambda: GitHubAppState(
        credentials=app_creds, load_status="ready"
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        connected = await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "stolen", "state": "test-state-value-123456"},
        )
        config = await client.get("/v1/agent/config")

    assert connected.status_code == 400
    assert config.json()["repos"] == []


async def test_disconnecting_removes_the_entitlement(store: FakeStorage, monkeypatch):
    """Revoking here is half of it; uninstalling on GitHub is the other half."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    from cloud_agent.api.deps import get_agent_app_credentials, get_github_app_state
    from cloud_agent.source_control.source_control_runtime import GitHubAppState

    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme"}],
        repos_by_installation={77: ["acme/service"]},
    )
    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    # The config and disconnect routes answer while the App is unavailable,
    # so they read it through the lenient dependency.
    app.dependency_overrides[get_github_app_state] = lambda: GitHubAppState(
        credentials=app_creds, load_status="ready"
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        await client.delete("/v1/agent/integrations/github/connections/77")
        after = await client.post(
            "/v1/agent/jobs",
            json=on_connection({"repo": "acme/service", "task_prompt": "fix it", "model": "m"}),
        )

    assert after.status_code == 403


_INSTALL_URL = "https://github.com/apps/agent-test/installations/new"


def _connectable_app(store: FakeStorage, app_creds: _FakeGitHubApp) -> FastAPI:
    """An app where users can connect their own GitHub: App, OAuth and install URL."""
    from cloud_agent.api.deps import get_agent_app_credentials, get_github_app_state
    from cloud_agent.source_control.source_control_runtime import GitHubAppState

    app = _build_app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    app.dependency_overrides[get_github_app_state] = lambda: GitHubAppState(
        credentials=app_creds, load_status="ready"
    )
    return app


async def test_connecting_records_the_account_even_before_any_installation(
    store: FakeStorage, monkeypatch
):
    """Having connected and having repository access are two different states."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(installations=[], repos_by_installation={})
    grants_store = _store_with_grants(store)
    app = _connectable_app(grants_store, app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        connected = await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        config = await client.get("/v1/agent/config")
        integrations = await client.get("/v1/agent/integrations")

    assert connected.status_code == 200
    assert connected.json()["connections"] == []
    assert connected.json()["install_url"].startswith(_INSTALL_URL)
    # Who connected is GitHub's answer for the exchanged token, and the token
    # itself is kept only encrypted.
    account = grants_store.github_accounts[_OWNER]
    assert (account["github_user_id"], account["login"]) == (583231, "octocat")
    assert "user-token-for-abc123" not in str(account)
    assert app_creds.cipher.decrypt(account["access_token_ciphertext"]) == "user-token-for-abc123"
    assert app_creds.cipher.decrypt(account["refresh_token_ciphertext"]) == "refresh-for-abc123"

    assert config.json()["github_connected"] is True
    assert config.json()["repos"] == []

    github_row = integrations.json()["providers"][0]
    assert github_row["connected"] is True
    assert github_row["accounts"] == []
    # Where repository access is added — including a personal account the App
    # is not installed on yet — is offered without an installation to manage.
    assert github_row["manage_url"].startswith(_INSTALL_URL)


async def test_connecting_offers_the_install_page_until_the_app_is_on_the_users_own_account(
    store: FakeStorage, monkeypatch
):
    """An organization's installation is not the user's own."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/service"], 88: ["octocat/dotfiles"]},
    )
    app = _connectable_app(_store_with_grants(store), app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        org_only = await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "first", "state": "test-state-value-first-1"},
        )
        # The user installs the App on their own account and comes back through
        # the same callback.
        app_creds.installations = [
            {"installation_id": 77, "account_login": "acme", "account_id": 1001},
            {"installation_id": 88, "account_login": "octocat", "account_id": 583231},
        ]
        with_own = await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "second", "state": "test-state-value-second-2"},
        )

    assert [row["installation_id"] for row in org_only.json()["connections"]] == [77]
    assert org_only.json()["repos"] == ["acme/service"]
    assert org_only.json()["install_url"].startswith(_INSTALL_URL)
    assert with_own.json()["install_url"] is None
    assert with_own.json()["repos"] == ["acme/service", "octocat/dotfiles"]


async def test_connecting_answers_without_waiting_for_a_slow_repository_listing(
    store: FakeStorage, monkeypatch
):
    """The connection is saved by then, and its owner is waiting to be told."""
    from cloud_agent.api import source_control

    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setattr(source_control, "_CONNECT_LISTING_WAIT_S", 0.05)
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/service"]},
    )

    async def never(user_token: str, installation_id: int):
        await asyncio.Event().wait()

    app_creds.writable_repositories_for_user = never
    app = _connectable_app(_store_with_grants(store), app_creds)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        connected = await asyncio.wait_for(
            client.post(
                "/v1/agent/integrations/github/connect",
                json={"code": "abc123", "state": "test-state-value-123456"},
            ),
            timeout=5,
        )

    assert connected.status_code == 200
    assert [row["installation_id"] for row in connected.json()["connections"]] == [77]
    assert connected.json()["repos"] == []


async def test_the_outcome_of_a_connect_is_its_own_and_not_an_earlier_ones(
    store: FakeStorage, monkeypatch
):
    """A reconnect that failed must not pass for saved because the user is connected."""
    monkeypatch.setenv(
        "AGENT_GITHUB_APP_INSTALL_URL", "https://github.com/apps/example/installations/new"
    )
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/service"]},
    )
    app = _connectable_app(_store_with_grants(store), app_creds)
    first, second = "first-state-value-123456", "second-state-value-12345"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

        async def connect(state: str) -> int:
            path = "/v1/agent/integrations/github/connect"
            return (await client.post(path, json={"code": "abc123", "state": state})).status_code

        async def outcome(state: str, provider: str = "github") -> dict[str, Any]:
            answer = await client.post(
                "/v1/agent/integrations/connect/outcome",
                json={"provider": provider, "state": state},
            )
            assert answer.status_code == 200
            return answer.json()

        nothing = {"saved": False, "connections": [], "install_url": None}
        assert await outcome(first) == nothing
        assert await connect(first) == 200
        saved = await outcome(first)
        app_creds.exchange_fails = True
        assert await connect(second) == 400
        assert await outcome(second) == nothing
        assert await outcome(first, "gitlab") == nothing
        assert await outcome("a-damaged-state-value-\u00e9") == nothing

    assert saved["saved"] is True
    assert [row["installation_id"] for row in saved["connections"]] == [77]
    # Only an organization has the App, so the install page is offered as the connect does.
    assert saved["install_url"].startswith("https://github.com/apps/example/installations/new")


async def test_a_connect_stands_when_its_outcome_cannot_be_noted(store: FakeStorage):
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/service"]},
    )
    grants = _store_with_grants(store)

    async def refuse(**_kwargs):
        raise RuntimeError("the database went away")

    grants.mark_oauth_state_saved = refuse
    app = _connectable_app(grants, app_creds)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        connected = await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )

    assert connected.status_code == 200


async def test_a_user_is_offered_only_the_repositories_they_can_push_to(
    store: FakeStorage, monkeypatch
):
    """The installation covers more than this user was given; only theirs are offered."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/secret", "acme/service", "acme/readonly"]},
        pushable={77: ["acme/service"]},
    )
    app = _connectable_app(_store_with_grants(store), app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        config = await client.get("/v1/agent/config")
        mine = await client.post(
            "/v1/agent/jobs",
            json=on_connection({"repo": "acme/service", "task_prompt": "fix it", "model": "m"}),
        )
        secret = await client.post(
            "/v1/agent/jobs",
            json=on_connection({"repo": "acme/secret", "task_prompt": "read it", "model": "m"}),
        )
        branches = await client.get("/v1/agent/branches", params={"repo": "acme/secret"})

    assert config.json()["repos"] == ["acme/service"]
    assert mine.status_code == 201
    assert secret.status_code == 403
    assert branches.status_code == 403
    # Asked as the user, with the token the connection exchanged.
    assert set(app_creds.listed_with) == {"user-token-for-abc123"}


async def test_a_token_github_refuses_is_forgotten_and_the_user_connects_again(
    store: FakeStorage, monkeypatch
):
    """A revoked authorization closes everything, and the composer asks to reconnect."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/service"]},
    )
    grants_store = _store_with_grants(store)
    app = _connectable_app(grants_store, app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        app_creds.refused_tokens.add("user-token-for-abc123")
        refused = await client.post(
            "/v1/agent/jobs",
            json=on_connection({"repo": "acme/service", "task_prompt": "fix it", "model": "m"}),
        )
        config = await client.get("/v1/agent/config")

    assert refused.status_code == 403
    assert "Reconnect GitHub" in refused.text
    assert grants_store.github_accounts[_OWNER]["access_token_ciphertext"] is None
    assert config.json()["github_connected"] is False
    assert config.json()["repos"] == []


@pytest.mark.parametrize("repositories", [{77: ["acme/service"]}, {}])
async def test_after_a_change_of_the_address_the_user_connects_again(
    store: FakeStorage, monkeypatch, repositories
):
    """No request goes out with the token, and it is good again at the address it is for."""
    from cloud_agent.source_control.github_user_token import ADDRESS_CHANGED

    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": number} for number in repositories],
        repos_by_installation=repositories,
    )
    grants_store = _store_with_grants(store)
    app = _connectable_app(grants_store, app_creds)

    async def seen(client: AsyncClient) -> tuple[Any, ...]:
        app_creds.listed_with.clear()
        config = (await client.get("/v1/agent/config")).json()
        [github, _gitlab] = (await client.get("/v1/agent/integrations")).json()["providers"]
        assert github["connected"] and github["connect_url"]
        reason = (github["error_code"], github["reconnect_reason"])
        return config["github_connected"], reason, config["repos"], set(app_creds.listed_with)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        connect = {"code": "abc123", "state": "test-state-value-123456"}
        await client.post("/v1/agent/integrations/github/connect", json=connect)
        assert grants_store.github_accounts[_OWNER]["connected_to"] == app_creds.api_address
        before = await seen(client)
        former, app_creds.api_address = app_creds.api_address, "https://github.example.org/api/v3"
        moved = await seen(client)
        task = {"repo": "acme/service", "task_prompt": "fix it", "model": "m"}
        refused = await client.post("/v1/agent/jobs", json=on_connection(task))
        app_creds.api_address = former
        assert await seen(client) == before
        app_creds.api_address = "https://github.example.org/api/v3"
        removed = await client.delete("/v1/agent/integrations/github")

    assert before[:2] == (True, (None, None))
    assert moved == (False, ("reconnect", "address_changed"), [], set())
    assert refused.status_code == 403
    if repositories:
        assert ADDRESS_CHANGED in refused.text
    assert removed.status_code == 200 and grants_store.github_accounts == {}
    assert app_creds.revoked == []


async def test_disconnecting_github_forgets_the_token_and_withdraws_the_authorization(
    store: FakeStorage, monkeypatch
):
    """The stored token is why this exists: removing installations one by one left it."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/service"]},
    )
    grants_store = _store_with_grants(store)
    app = _connectable_app(grants_store, app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        removed = await client.delete("/v1/agent/integrations/github")
        config = await client.get("/v1/agent/config")
        after = await client.post(
            "/v1/agent/jobs",
            json=on_connection({"repo": "acme/service", "task_prompt": "fix it", "model": "m"}),
        )

    assert removed.status_code == 200
    github_row = removed.json()["providers"][0]
    assert (github_row["connected"], github_row["accounts"]) == (False, [])
    assert removed.json()["providers"][1]["provider"] == "gitlab", "the page's whole state"
    assert app_creds.revoked == ["user-token-for-abc123"]
    assert grants_store.github_accounts == {}
    assert config.json()["github_connected"] is False
    assert after.status_code == 403


async def test_github_connect_first_is_revoked_by_later_disconnect(store: FakeStorage, monkeypatch):
    """The whole-grant lock makes a later disconnect win after OAuth completes."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/service"]},
    )
    grants_store = _store_with_grants(store)
    came = _watch_turns(monkeypatch)
    original_exchange = app_creds.exchange_user_code
    exchange_started = asyncio.Event()
    release_exchange = asyncio.Event()

    async def blocked_exchange(code: str):
        exchange_started.set()
        await release_exchange.wait()
        return await original_exchange(code)

    app_creds.exchange_user_code = blocked_exchange
    app = _connectable_app(grants_store, app_creds)
    connect: asyncio.Task | None = None
    disconnect: asyncio.Task | None = None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        try:
            connect = asyncio.create_task(
                client.post(
                    "/v1/agent/integrations/github/connect",
                    json={"code": "connect-first", "state": "connect-first-state-value"},
                ),
                name="github-connect-first",
            )
            await asyncio.wait_for(exchange_started.wait(), timeout=30)
            disconnect = asyncio.create_task(
                client.delete("/v1/agent/integrations/github"),
                name="github-disconnect-second",
            )
            for _ in range(3000):
                if "github-disconnect-second" in came:
                    break
                await asyncio.sleep(0.01)
            assert "github-disconnect-second" in came
            assert not disconnect.done(), "disconnect bypassed the in-flight OAuth exchange"

            release_exchange.set()
            connected, removed = await asyncio.gather(connect, disconnect)
        finally:
            release_exchange.set()
            pending = [
                task for task in (connect, disconnect) if task is not None and not task.done()
            ]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    assert connected.status_code == 200
    assert removed.status_code == 200
    assert app_creds.revoked == ["user-token-for-connect-first"]
    assert grants_store.github_accounts == {}
    assert grants_store.grants.get(_OWNER, {}) == {}


async def test_github_disconnect_first_blocks_exchange_then_reconnect_wins(
    store: FakeStorage, monkeypatch
):
    """A reconnect mints its grant only after an earlier full revoke completes."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme", "account_id": 1001}],
        repos_by_installation={77: ["acme/service"]},
    )
    grants_store = _store_with_grants(store)
    came = _watch_turns(monkeypatch)
    app = _connectable_app(grants_store, app_creds)
    revoke_started = asyncio.Event()
    release_revoke = asyncio.Event()
    exchange_started = asyncio.Event()
    original_revoke = app_creds.revoke_user_authorization
    original_exchange = app_creds.exchange_user_code

    async def blocked_revoke(access_token: str) -> None:
        revoke_started.set()
        await release_revoke.wait()
        await original_revoke(access_token)

    async def observed_exchange(code: str):
        exchange_started.set()
        return await original_exchange(code)

    disconnect: asyncio.Task | None = None
    reconnect: asyncio.Task | None = None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        old = await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "old", "state": "old-state-value-123456"},
        )
        assert old.status_code == 200
        app_creds.revoke_user_authorization = blocked_revoke
        app_creds.exchange_user_code = observed_exchange
        try:
            disconnect = asyncio.create_task(
                client.delete("/v1/agent/integrations/github"),
                name="github-disconnect-first",
            )
            await asyncio.wait_for(revoke_started.wait(), timeout=30)
            reconnect = asyncio.create_task(
                client.post(
                    "/v1/agent/integrations/github/connect",
                    json={"code": "new", "state": "new-state-value-123456"},
                ),
                name="github-connect-second",
            )
            for _ in range(3000):
                if "github-connect-second" in came:
                    break
                await asyncio.sleep(0.01)
            assert "github-connect-second" in came
            assert not exchange_started.is_set(), "reconnect exchanged before revoke completed"

            release_revoke.set()
            removed, connected = await asyncio.gather(disconnect, reconnect)
        finally:
            release_revoke.set()
            pending = [
                task for task in (disconnect, reconnect) if task is not None and not task.done()
            ]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    assert removed.status_code == 200
    assert connected.status_code == 200
    assert app_creds.revoked == ["user-token-for-old"]
    account = grants_store.github_accounts[_OWNER]
    assert app_creds.cipher.decrypt(account["access_token_ciphertext"]) == "user-token-for-new"
    assert grants_store.grants[_OWNER] == {77: "acme"}


async def test_refresh_asks_github_again_rather_than_reusing_the_last_answer(
    store: FakeStorage, monkeypatch
):
    """The composer's Refresh is for a repository just given to the App on GitHub."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    app_creds = _FakeGitHubApp(installations=[], repos_by_installation={})
    app = _connectable_app(_store_with_grants(store), app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/v1/agent/config")
        assert app_creds.forgotten == []
        fresh = await client.get("/v1/agent/config", params={"fresh": "true"})

    assert fresh.status_code == 200
    assert app_creds.forgotten == [_OWNER]


async def test_reconnecting_keeps_only_the_installations_github_still_reports(
    store: FakeStorage, monkeypatch
):
    """An installation the user lost stays granted only until they reconnect."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[
            {"installation_id": 77, "account_login": "acme"},
            {"installation_id": 88, "account_login": "octocat"},
        ],
        repos_by_installation={77: ["acme/service"], 88: ["octocat/dotfiles"]},
    )
    grants_store = _store_with_grants(store)
    app = _connectable_app(grants_store, app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "first", "state": "test-state-value-first-1"},
        )
        before = await client.get("/v1/agent/config")
        app_creds.installations = [{"installation_id": 88, "account_login": "octocat"}]
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "second", "state": "test-state-value-second-2"},
        )
        after = await client.get("/v1/agent/config")
        lost = await client.post(
            "/v1/agent/jobs",
            json=on_connection({"repo": "acme/service", "task_prompt": "fix it", "model": "m"}),
        )

    assert before.json()["repos"] == ["acme/service", "octocat/dotfiles"]
    assert after.json()["repos"] == ["octocat/dotfiles"]
    assert grants_store.grants[_OWNER] == {88: "octocat"}
    assert lost.status_code == 403


async def test_an_allowlisted_repository_does_not_stand_in_for_connecting(
    store: FakeStorage, monkeypatch
):
    """Where users can connect GitHub, they connect before choosing anything."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "acme/public")
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(installations=[], repos_by_installation={})
    app = _connectable_app(_store_with_grants(store), app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        config = await client.get("/v1/agent/config")

    assert config.json()["repos"] == ["acme/public"]
    assert config.json()["github_connected"] is False


async def test_with_nothing_to_connect_to_the_allowlist_is_the_whole_entitlement(
    store: FakeStorage, monkeypatch
):
    """The dogfood shape: no connectable App, so an allowlisted repository runs."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "acme/public")
    monkeypatch.delenv("AGENT_GITHUB_APP_INSTALL_URL", raising=False)
    app = _build_app(_store_with_grants(store))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        config = await client.get("/v1/agent/config")

    assert config.json()["repos"] == ["acme/public"]
    assert config.json()["github_connected"] is True


async def test_a_connection_with_no_token_is_made_again_before_anything_runs(
    store: FakeStorage, monkeypatch
):
    """Grants from before users' tokens were kept: GitHub cannot be asked as them."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    grants_store = _store_with_grants(store)
    await grants_store.record_repo_grant(user_id=_OWNER, installation_id=77, account_login="acme")
    app_creds = _FakeGitHubApp(installations=[], repos_by_installation={77: ["acme/service"]})
    app = _connectable_app(grants_store, app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        config = await client.get("/v1/agent/config")
        integrations = await client.get("/v1/agent/integrations")
        refused = await client.post(
            "/v1/agent/jobs",
            json=on_connection({"repo": "acme/service", "task_prompt": "fix it", "model": "m"}),
        )

    assert config.json()["github_connected"] is False
    assert config.json()["repos"] == []
    assert integrations.json()["providers"][0]["connected"] is False
    assert refused.status_code == 403
    assert "Reconnect GitHub" in refused.text


# ── Issue #47: a GitHub App this process could not load ────────────────────


@pytest.fixture(scope="module")
def app_private_pem() -> str:
    """A real key: recovery signs with it, as the running service would."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


class _StepClock:
    """The runtime's monotonic clock, moved by the test instead of waited for."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def _app_with_unloaded_github(
    store: FakeStorage, key_path: Any, clock: _StepClock, minter: Any
) -> FastAPI:
    """An app whose GitHub App is configured but whose key is not there yet."""
    from cloud_agent.api.deps import get_agent_app_credentials
    from cloud_agent.source_control.source_control_runtime import (
        GitHubAppProvider,
        GitLabOAuthLoad,
        SourceControlRuntime,
    )

    app = _build_app(store)
    del app.dependency_overrides[get_agent_app_credentials]
    provider = GitHubAppProvider(
        {"AGENT_GITHUB_APP_ID": "12345", "AGENT_GITHUB_APP_PRIVATE_KEY_PATH": str(key_path)},
        clock=clock,
        credentials_factory=lambda config: minter,
    )
    use_services(
        app, source_control=SourceControlRuntime(github=provider, gitlab=GitLabOAuthLoad({}))
    )
    return app


async def test_an_unloaded_github_app_is_temporarily_unavailable_until_its_key_loads(
    store: FakeStorage, tmp_path, app_private_pem: str
):
    """What a user meets during the outage, and after it, in one process."""
    grants_store = _store_with_grants(store)
    key = tmp_path / "github-app.pem"
    clock = _StepClock()
    minter = _FakeGitHubApp(installations=[], repos_by_installation={77: ["acme/service"]})
    await grants_store.connect_github_account(
        user_id=_OWNER,
        github_user_id=583231,
        login="octocat",
        installations=[{"installation_id": 77, "account_login": "acme"}],
        connected_to=minter.api_address,
        access_token_ciphertext=minter.cipher.encrypt("user-token-for-earlier"),
    )
    app = _app_with_unloaded_github(grants_store, key, clock, minter)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await _create_job_raw(client)
        branches = await client.get("/v1/agent/branches", params={"repo": "owner/name"})
        integrations = await client.get("/v1/agent/integrations")
        config = await client.get("/v1/agent/config")

        key.write_text(app_private_pem)
        clock.now += 30
        recreated = await _create_job_raw(client)
        integrations_after = await client.get("/v1/agent/integrations")
        config_after = await client.get("/v1/agent/config")

    for refused in (created, branches):
        assert refused.status_code == 503
        assert refused.headers["retry-after"] == "30"
        assert refused.json()["detail"]["error"]["type"] == "source_control_unavailable"
        assert refused.json()["detail"]["error"]["provider"] == "github"

    assert integrations.status_code == 200
    github_row, gitlab_row = integrations.json()["providers"]
    assert github_row["load_status"] == "unavailable"
    assert (github_row["configured"], github_row["connect_url"]) == (False, None)
    assert github_row["connected"] is True, "an outage is not a lost connection"
    assert [account["label"] for account in github_row["accounts"]] == ["acme"]
    assert github_row["repositories"] == []
    assert gitlab_row["load_status"] == "unconfigured"

    assert config.status_code == 200
    assert config.json()["github_load_status"] == "unavailable"
    assert config.json()["github_connected"] is False
    assert config.json()["runtimes"], "the rest of the composer's answers still hold"

    assert recreated.status_code == 201
    github_after = integrations_after.json()["providers"][0]
    assert github_after["load_status"] == "ready"
    assert [repo["name"] for repo in github_after["repositories"]] == ["acme/service"]
    assert config_after.json()["github_load_status"] == "ready"
    assert config_after.json()["github_connected"] is True


async def test_a_connection_can_be_removed_while_the_app_is_unloaded(store: FakeStorage, tmp_path):
    """The grant is this service's own row; removing it never needed GitHub."""
    grants_store = _store_with_grants(store)
    await grants_store.record_repo_grant(user_id=_OWNER, installation_id=77, account_login="acme")
    minter = _FakeGitHubApp(installations=[], repos_by_installation={})
    app = _app_with_unloaded_github(grants_store, tmp_path / "github-app.pem", _StepClock(), minter)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        removed = await client.delete("/v1/agent/integrations/github/connections/77")

    assert removed.status_code == 200
    assert removed.json()["connections"] == []
    assert grants_store.grants[_OWNER] == {}


async def test_a_claim_while_the_app_is_unloaded_leaves_the_job_queued(
    store: FakeStorage, tmp_path, app_private_pem: str
):
    """The runner is told to come back: no attempt spent, nothing minted."""
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        job_id = await _create_job(client)
    key = tmp_path / "github-app.pem"
    clock = _StepClock()
    minter = _FakeGitHubApp(installations=[], repos_by_installation={})
    app = _app_with_unloaded_github(store, key, clock, minter)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        refused = await client.post("/v1/agent/worker/claim", json=_claim_body())
        while_down = dict(store.jobs[job_id])

        key.write_text(app_private_pem)
        clock.now += 30
        claimed = await client.post("/v1/agent/worker/claim", json=_claim_body())

    assert refused.status_code == 503
    assert refused.json()["detail"]["error"]["type"] == "source_control_unavailable"
    assert (while_down["state"], while_down["current_attempt_id"]) == ("queued", None)
    assert claimed.status_code == 200
    assert claimed.json()["job_id"] == job_id
    assert claimed.json()["clone_token"] == "ghs_x"


async def test_a_turn_finishes_while_the_app_is_unloaded_and_its_wakeup_waits(
    store: FakeStorage, tmp_path
):
    """The finish is recorded and acknowledged; only the next goal round waits."""
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        job_id = await _create_job(client)
        claim = await client.post("/v1/agent/worker/claim", json=_claim_body())
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    claimed_wakeups: list[str | None] = []
    original_claim = store.goal_wakeups.claim_wakeups

    async def counting_claim(
        *, thread_id: str | None = None, **_options: Any
    ) -> list[dict[str, Any]]:
        claimed_wakeups.append(thread_id)
        return await original_claim(thread_id=thread_id)

    store.goal_wakeups.claim_wakeups = counting_claim
    minter = _FakeGitHubApp(installations=[], repos_by_installation={})
    app = _app_with_unloaded_github(store, tmp_path / "github-app.pem", _StepClock(), minter)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        finish = await client.post(
            f"/v1/agent/worker/jobs/{job_id}/finish",
            json={"state": "succeeded"},
            headers=auth,
        )

    assert finish.status_code == 200
    assert store.jobs[job_id]["state"] == "succeeded"
    assert claimed_wakeups == [], "no wakeup may be claimed while the App is unloaded"


async def test_a_finish_drains_only_its_own_conversations_goal_wakeups(
    client: AsyncClient, store: FakeStorage
):
    """The goal drain a finish runs names the finished turn's conversation."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body())
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    claims: list[str | None] = []
    original_claim = store.goal_wakeups.claim_wakeups

    async def recording_claim(
        *, thread_id: str | None = None, **_options: Any
    ) -> list[dict[str, Any]]:
        claims.append(thread_id)
        return await original_claim(thread_id=thread_id)

    store.goal_wakeups.claim_wakeups = recording_claim
    finish = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "succeeded"}, headers=auth
    )

    assert finish.status_code == 200
    assert claims == [store.jobs[job_id]["thread_id"]]


async def test_a_branch_is_pinned_to_a_commit_at_creation(store: FakeStorage, monkeypatch):
    """A job records the sha, never the branch name."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    from cloud_agent.api.deps import get_agent_app_credentials

    class BranchApp(_FakeGitHubApp):
        async def resolve_ref(self, repo: str, ref: str) -> str:
            assert ref == "dev"
            return "f" * 40

    app_creds = BranchApp(installations=[], repos_by_installation={})
    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/v1/agent/jobs",
            json=on_connection(
                {
                    "repo": "owner/name",
                    "task_prompt": "fix it",
                    "model": "m",
                    "base_ref": "dev",
                    "metadata": {"_agent_base_ref": "spoofed", "ticket": "ABC-1"},
                }
            ),
        )

    assert created.status_code == 201
    assert created.json()["base_sha"] == "f" * 40
    assert created.json()["base_ref"] == "dev"
    assert created.json()["output_branch"].startswith("agent/")
    assert created.json()["metadata"] == {"ticket": "ABC-1"}


async def test_reserved_base_ref_metadata_cannot_invent_a_branch(client: AsyncClient):
    """Without base_ref, caller metadata must not forge the Git panel's base branch."""
    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {
                "repo": "owner/name",
                "task_prompt": "fix it",
                "model": "m",
                "metadata": {"_agent_base_ref": "forged"},
            }
        ),
    )

    assert created.status_code == 201
    assert created.json()["base_ref"] is None
    assert created.json()["metadata"] is None


async def test_an_unresolvable_branch_is_refused_at_creation(store: FakeStorage, monkeypatch):
    """Better a clear 400 than a job queued against a ref that does not exist."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    from cloud_agent.api.deps import get_agent_app_credentials

    class BrokenBranchApp(_FakeGitHubApp):
        async def resolve_ref(self, repo: str, ref: str) -> str:
            raise RuntimeError("no such branch")

    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: BrokenBranchApp(
        installations=[], repos_by_installation={}
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/v1/agent/jobs",
            json=on_connection(
                {
                    "repo": "owner/name",
                    "task_prompt": "fix it",
                    "model": "m",
                    "base_ref": "nope",
                }
            ),
        )

    assert created.status_code == 400
    assert "nope" in created.text


@pytest.mark.parametrize("base_ref", ["../../../../installation/repositories", "-main"])
async def test_a_base_ref_git_would_refuse_never_reaches_github(
    store: FakeStorage, monkeypatch, base_ref
):
    """The ref is sent inside a GitHub API path, so only a real ref name is accepted."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    from cloud_agent.api.deps import get_agent_app_credentials

    resolved: list[str] = []

    class RecordingApp(_FakeGitHubApp):
        async def resolve_ref(self, repo: str, ref: str) -> str:
            resolved.append(ref)
            return "f" * 40

    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: RecordingApp(
        installations=[], repos_by_installation={}
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/v1/agent/jobs",
            json=on_connection(
                {
                    "repo": "owner/name",
                    "task_prompt": "fix it",
                    "model": "m",
                    "base_ref": base_ref,
                }
            ),
        )

    assert created.status_code == 422
    assert "base_ref" in created.text
    assert resolved == []


class _HistoryApp(_FakeGitHubApp):
    """Resolves every ref to ``resolved``; only ``on_branch`` is in branch history."""

    def __init__(self, *, resolved: str, on_branch: set[str]) -> None:
        super().__init__(installations=[], repos_by_installation={})
        self.resolved = resolved
        self.on_branch = on_branch
        self.checked: list[tuple[str, str, str | None]] = []

    async def resolve_ref(self, repo: str, ref: str) -> str:
        return self.resolved

    async def require_commit_on_branch(
        self, repo: str, sha: str, *, branch: str | None = None
    ) -> str:
        from cloud_agent.source_control.github_app import CommitNotOnBranch

        self.checked.append((repo, sha, branch))
        if sha not in self.on_branch:
            raise CommitNotOnBranch(f"commit {sha[:12]} is not in the history of branch 'main'")
        return branch or "main"


async def _create_with_history_app(
    store: FakeStorage, monkeypatch, app_creds: _HistoryApp, **fields: str
) -> Any:
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    from cloud_agent.api.deps import get_agent_app_credentials

    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(
            "/v1/agent/jobs",
            json=on_connection(
                {"repo": "owner/name", "task_prompt": "fix it", "model": "m", **fields}
            ),
        )


@pytest.mark.parametrize(
    "fields",
    [
        # A named commit, with and without the branch it claims to come from.
        {"base_sha": "c" * 40, "base_ref": "dev"},
        # A ref that resolves to such a commit is the same request.
        {"base_ref": "refs/pull/5/head"},
    ],
)
async def test_a_base_outside_the_repository_history_is_refused_at_creation(
    store: FakeStorage, monkeypatch, fields
):
    """GitHub serves a fork's pull request head by hash; that is not this repository's history."""
    app_creds = _HistoryApp(resolved="c" * 40, on_branch={"f" * 40})
    jobs_before = dict(store.jobs)

    created = await _create_with_history_app(store, monkeypatch, app_creds, **fields)

    assert created.status_code == 400, created.text
    error = created.json()["detail"]["error"]
    assert error["type"] == "invalid_request"
    assert "not in the history of branch" in error["message"]
    assert "base_ref" in error["message"]
    assert app_creds.checked == [("owner/name", "c" * 40, fields.get("base_ref"))]
    assert store.jobs == jobs_before


@pytest.mark.parametrize("fields", [{"base_sha": "f" * 40, "base_ref": "dev"}, {}])
async def test_a_base_on_its_branch_is_accepted_at_creation(
    store: FakeStorage, monkeypatch, fields
):
    """Only a base that exists is checked, and one on its branch is kept as named."""
    app_creds = _HistoryApp(resolved="f" * 40, on_branch={"f" * 40})

    created = await _create_with_history_app(store, monkeypatch, app_creds, **fields)

    assert created.status_code == 201, created.text
    assert created.json()["base_sha"] == fields.get("base_sha")
    expected = [("owner/name", "f" * 40, fields.get("base_ref"))] if fields else []
    assert app_creds.checked == expected


async def test_branches_are_only_listed_for_an_entitled_repo(store: FakeStorage, monkeypatch):
    """This reads through the platform's installation, so it needs the same gate."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    from cloud_agent.api.deps import get_agent_app_credentials

    class BranchApp(_FakeGitHubApp):
        async def branches_for_repo(self, repo: str) -> dict[str, Any]:
            return {"default": "main", "branches": ["main", "dev"], "truncated": True}

    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: BranchApp(
        installations=[], repos_by_installation={}
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        mine = await client.get("/v1/agent/branches", params={"repo": "owner/name"})
        theirs = await client.get("/v1/agent/branches", params={"repo": "someone/private"})

    assert mine.status_code == 200
    assert mine.json() == {"default": "main", "branches": ["main", "dev"], "truncated": True}
    assert theirs.status_code == 403


async def test_branches_are_not_listed_for_a_name_with_a_trailing_newline(
    store: FakeStorage, monkeypatch
):
    """``owner/name`` and a newline is no repository, whatever the allowlist covers."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/*")
    from cloud_agent.api.deps import get_agent_app_credentials

    asked: list[str] = []

    class BranchApp(_FakeGitHubApp):
        async def branches_for_repo(self, repo: str) -> dict[str, Any]:
            asked.append(repo)
            return {"default": "main", "branches": ["main"], "truncated": False}

    app = _build_app(_store_with_grants(store))
    app.dependency_overrides[get_agent_app_credentials] = lambda: BranchApp(
        installations=[], repos_by_installation={}
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        listed = await client.get("/v1/agent/branches", params={"repo": "owner/name"})
        newline = await client.get("/v1/agent/branches", params={"repo": "owner/name\n"})

    assert listed.status_code == 200
    assert newline.status_code == 422, newline.text
    [refusal] = newline.json()["detail"]
    assert refusal["loc"] == ["query", "repo"]
    assert asked == ["owner/name"]


@pytest.mark.parametrize(
    ("unreachable", "listed"),
    [(set(), ["acme/service", "octo/app"]), ({88}, ["acme/service"]), ({77, 88}, [])],
    ids=["all-answer", "one-does-not", "none-answers"],
)
async def test_a_list_that_github_did_not_complete_says_so(
    store: FakeStorage, monkeypatch, unreachable, listed
):
    """Otherwise an outage reads as a connection that covers no repository."""
    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = _FakeGitHubApp(
        installations=[
            {"installation_id": 77, "account_login": "acme"},
            {"installation_id": 88, "account_login": "octo"},
        ],
        repos_by_installation={77: ["acme/service"], 88: ["octo/app"]},
    )
    app = _connectable_app(_store_with_grants(store), app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        app_creds.unreachable = unreachable
        config = (await client.get("/v1/agent/config")).json()
        integrations = (await client.get("/v1/agent/integrations")).json()
        # GitHub is back. The failure is still the answer, until its reader asks again.
        app_creds.unreachable = set()
        config_after = (await client.get("/v1/agent/config")).json()
        config_again = (await client.get("/v1/agent/config?retry=true")).json()

    assert config_after["repos"] == listed
    assert config_after["repos_incomplete"] is bool(unreachable)
    assert config_again["repos"] == ["acme/service", "octo/app"]
    assert not config_again["repos_incomplete"]
    assert config["github_connected"] is True
    assert config["repos"] == listed
    assert config["repos_incomplete"] is bool(unreachable)
    row = integrations["providers"][0]
    assert row["connected"] is True
    assert [repo["name"] for repo in row["repositories"]] == listed
    assert row["error_code"] == ("unreachable" if unreachable else None)
    assert bool(row["error"]) is bool(unreachable)


async def test_a_list_that_an_organization_cuts_names_it_and_is_no_outage(
    store: FakeStorage, monkeypatch
):
    """The pages said that GitHub could not be reached, or that there was no repository."""
    from cloud_agent.source_control.github_app import AccessWithheld
    from cloud_agent.source_control.github_refusals import Withheld

    class SignOnRequired(_FakeGitHubApp):
        serves_github_com = True

        async def writable_repositories_for_user(self, user_token: str, installation_id: int):
            raise AccessWithheld(Withheld("single_sign_on"), repositories=("acme/open",))

    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    app_creds = SignOnRequired(
        installations=[{"installation_id": 77, "account_login": "acme"}],
        repos_by_installation={77: ["acme/service"]},
    )
    app = _connectable_app(_store_with_grants(store), app_creds)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        config = (await client.get("/v1/agent/config")).json()
        integrations = (await client.get("/v1/agent/integrations")).json()

    assert config["repos"] == ["acme/open"]
    assert (config["repos_incomplete"], config["repos_withheld"]) == (True, True)
    row = integrations["providers"][0]
    assert (row["error"], row["error_code"]) == (None, None)
    assert row["withheld"] == [
        {
            "organization": "acme",
            "reason": "single_sign_on",
            "sign_on_url": "https://github.com/orgs/acme/sso",
        }
    ]


async def test_a_list_that_github_takes_too_long_over_is_answered_without_the_rest(
    store: FakeStorage, monkeypatch
):
    """New task starts nothing while it waits for this answer, and the listing goes on without it.

    An installation that takes longer than one answer waits is listed by a later one: ended with
    each answer, its listing would never be whole.
    """
    from cloud_agent.api import config as config_api, source_control as source_control_api

    monkeypatch.delenv("AGENT_REPO_ALLOWLIST", raising=False)
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    monkeypatch.setattr(config_api, "_LISTING_WAIT_S", 0.05)
    monkeypatch.setattr(source_control_api, "_PAGE_LISTING_WAIT_S", 0.05)

    class SlowApp(_FakeGitHubApp):
        async def writable_repositories_for_user(self, user_token: str, installation_id: int):
            asked.append(installation_id)
            await answers.wait()
            return await super().writable_repositories_for_user(user_token, installation_id)

    asked: list[int] = []
    answers = asyncio.Event()
    app_creds = SlowApp(
        installations=[{"installation_id": 77, "account_login": "acme"}],
        repos_by_installation={77: ["acme/service"]},
    )
    app = _connectable_app(_store_with_grants(store), app_creds)
    transport = ASGITransport(app=app)
    async with (
        asyncio.timeout(20),
        AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )
        for _ in range(2):
            config = (await client.get("/v1/agent/config")).json()
            assert (config["github_connected"], config["repos_incomplete"]) == (True, True)
            assert config["repos_reading"]
        [github, _] = (await client.get("/v1/agent/integrations")).json()["providers"]
        assert (github["repositories_reading"], github["error_code"]) == (True, None)
        # The connect asked too. Every answer since waited for the listing it left running.
        assert asked == [77]

        answers.set()
        config = (await client.get("/v1/agent/config")).json()
    assert (config["repos"], config["repos_incomplete"]) == (["acme/service"], False)
    assert not config["repos_reading"]


async def test_a_stored_token_that_cannot_be_read_asks_for_a_new_connection(
    store: FakeStorage, monkeypatch
):
    """No waiting mends it, so it is not reported as GitHub's outage."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "lab/shared")
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    from cloud_agent.source_control import entitlement
    from cloud_agent.source_control.source_control import SourceControlError

    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme"}],
        repos_by_installation={77: ["acme/service"]},
    )
    connected = _store_with_grants(store)
    app = _connectable_app(connected, app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )

        async def unreadable(*_: Any, **__: Any) -> None:
            raise SourceControlError("stored source-control credential could not be decrypted")

        monkeypatch.setattr(entitlement, "user_access_token", unreadable)
        config = (await client.get("/v1/agent/config")).json()
        integrations = (await client.get("/v1/agent/integrations")).json()
        with pytest.raises(entitlement.GitHubReconnectRequired):
            await entitlement.require_entitled_repo(
                "acme/service",
                next(iter(store.grants)),
                store=connected.source_control,
                app_credentials=app_creds,
            )

    assert (config["github_connected"], config["repos_incomplete"]) == (False, False)
    assert config["repos"] == ["lab/shared"]
    row = integrations["providers"][0]
    assert (row["connected"], row["error_code"]) == (True, "reconnect")
    assert row["connect_url"]


async def test_a_token_that_cannot_be_renewed_now_leaves_the_list_incomplete(
    store: FakeStorage, monkeypatch
):
    """The connection stands, but GitHub could not be asked for anything."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "lab/shared")
    monkeypatch.setenv("AGENT_GITHUB_APP_INSTALL_URL", _INSTALL_URL)
    from cloud_agent.source_control import entitlement
    from cloud_agent.source_control.github_user_token import UserTokenUnavailable

    app_creds = _FakeGitHubApp(
        installations=[{"installation_id": 77, "account_login": "acme"}],
        repos_by_installation={77: ["acme/service"]},
    )
    app = _connectable_app(_store_with_grants(store), app_creds)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/v1/agent/integrations/github/connect",
            json={"code": "abc123", "state": "test-state-value-123456"},
        )

        async def unavailable(*_: Any, **__: Any) -> None:
            raise UserTokenUnavailable("GitHub did not renew the token")

        monkeypatch.setattr(entitlement, "user_access_token", unavailable)
        config = (await client.get("/v1/agent/config")).json()

    assert config["github_connected"] is True
    assert (config["repos"], config["repos_incomplete"]) == (["lab/shared"], True)
