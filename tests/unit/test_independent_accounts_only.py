"""Cloud Agent has one account system, and models run only on owners' connections.

Gateway sign-in, Gateway admission and Gateway inference are gone, not hidden
behind a setting: their modules, routes and variables do not exist, and a turn
that names no model connection is refused rather than run anywhere else.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from tests.support.owners import (
    CONNECTION_ID,
    CONNECTION_MODEL,
    FakeConnections,
    account_record,
    use_session_secret,
)

from cloud_agent.accounts import config
from cloud_agent.accounts.directory import (
    LocalDirectoryUnavailable,
    LocalOwnerDirectory,
    OwnerDirectoryError,
)
from cloud_agent.application.job_admission import _admit_model
from cloud_agent.application.model_connections import model_connections_enabled
from cloud_agent.bootstrap.identity import bind_identity_source
from cloud_agent.schemas import AgentJobCreate

pytestmark = pytest.mark.asyncio

_OWNER = {"user_id": "01J0000000000000000000OWNR"}


class _UntouchablePool:
    """A pool whose first use fails the test: refusal must come before the database."""

    def __getattr__(self, name: str):
        raise AssertionError(f"the database was touched ({name}) before configuration was checked")


@pytest.mark.parametrize(
    "module",
    [
        "cloud_agent.gateway",
        "cloud_agent.identity",
        "cloud_agent.grants",
        "cloud_agent_host.inference",
    ],
)
async def test_no_gateway_module_remains(module):
    assert importlib.util.find_spec(module) is None


async def test_the_app_serves_no_gateway_route():
    from cloud_agent.app import create_app

    paths = set(create_app().openapi()["paths"])
    assert "/v1/session/me" in paths
    assert "/v1/session/logout" in paths
    for removed in (
        "/v1/session/login",
        "/v1/session/callback",
        "/v1/agent/model-preference",
        "/v1/agent/jobs/{job_id}/attempts/{attempt_id}/messages/{message_id}/request",
        "/v1/agent/jobs/{job_id}/usage/refresh",
        "/v1/agent/jobs/{job_id}/thread/model-ttft",
    ):
        assert removed not in paths
    assert not [
        path
        for path in paths
        if "oncall" in path or "llm-request" in path or path.endswith("/model-ttft")
    ]
    assert not [path for path in paths if path.startswith("/admin/agent/steps")]


async def test_the_prompt_rewrite_that_came_back_runs_on_a_model_connection():
    """The Gateway-grant rewrite stays removed; this one calls the owner's chosen connection.

    See "Improve prompt" in ``docs/developer/web-app.md``.
    """
    from cloud_agent.api import prompt_rewrite as api
    from cloud_agent.application import prompt_rewrite as service

    source = (inspect.getsource(api) + inspect.getsource(service)).lower()
    assert "gateway" not in source and "grant" not in source
    assert "/v1/agent/prompts/rewrite" in {
        route.path
        for route in api.router.routes  # type: ignore[attr-defined]
    }


async def test_startup_needs_the_account_key(monkeypatch):
    monkeypatch.delenv(config.ENV_LOCAL_SESSION_SECRET, raising=False)
    with pytest.raises(config.LocalAuthNotConfigured, match=config.ENV_LOCAL_SESSION_SECRET):
        await bind_identity_source(_UntouchablePool())


async def test_startup_needs_the_connection_key(monkeypatch):
    use_session_secret(monkeypatch)
    monkeypatch.delenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", raising=False)
    with pytest.raises(config.LocalAuthNotConfigured, match="AGENT_SOURCE_CONTROL_ENCRYPTION_KEY"):
        await bind_identity_source(_UntouchablePool())


async def test_connections_are_on_unless_switched_off(monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_CONNECTIONS_ENABLED", raising=False)
    assert model_connections_enabled() is True
    for off in ("false", "0", "no"):
        monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", off)
        assert model_connections_enabled() is False


async def test_a_job_on_the_owners_connection_is_admitted(monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_CONNECTIONS_ENABLED", raising=False)
    body = AgentJobCreate(
        repo=None,
        task_prompt="fix it",
        model=CONNECTION_MODEL,
        model_connection_id=CONNECTION_ID,
    )
    assert await _admit_model(body, _OWNER, connections=FakeConnections()) == (
        CONNECTION_MODEL,
        None,
    )


async def test_the_directory_refuses_an_account_that_cannot_sign_in():
    class _Accounts:
        async def get_account(self, user_id):
            return None

    with pytest.raises(OwnerDirectoryError) as refused:
        await LocalOwnerDirectory(_Accounts()).agent_access("missing")
    assert (refused.value.status_code, refused.value.error_type) == (403, "subject_unavailable")


async def test_an_unreadable_store_is_no_verdict():
    class _Accounts:
        async def get_account(self, user_id):
            raise ConnectionError("database down")

    with pytest.raises(LocalDirectoryUnavailable) as refused:
        await LocalOwnerDirectory(_Accounts()).agent_access("anyone")
    assert refused.value.status_code == 503


async def test_owner_directory_is_built_over_the_store_when_the_lifespan_did_not():
    from cloud_agent.api.deps import get_owner_directory

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(storage=SimpleNamespace(local_accounts=object())))
    )
    owners = await get_owner_directory(request)
    assert isinstance(owners, LocalOwnerDirectory)
    assert await get_owner_directory(request) is owners


async def test_owner_directory_without_a_store_refuses():
    from cloud_agent.api.deps import get_owner_directory, require_agent_access

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    owners = await get_owner_directory(request)
    with pytest.raises(HTTPException) as refused:
        await require_agent_access(owners, "anyone")
    assert refused.value.status_code == 503
    with pytest.raises(OwnerDirectoryError):
        await owners.user_email("anyone")
    with pytest.raises(OwnerDirectoryError):
        await owners.user_name("anyone")
    with pytest.raises(OwnerDirectoryError):
        await owners.account_standing("anyone")


async def test_owner_directory_says_whether_an_account_may_use_agent_for_the_team_pages():
    records = {
        "member": account_record("member"),
        "suspended": account_record("suspended", status="suspended"),
        "waiting": account_record("waiting", approved=False),
    }

    class _Accounts:
        async def get_account(self, user_id):
            return records.get(user_id)

    owners = LocalOwnerDirectory(_Accounts())
    assert await owners.account_standing("member") == "active"
    assert await owners.account_standing("suspended") == "suspended"
    assert await owners.account_standing("waiting") == "no_access"
    with pytest.raises(OwnerDirectoryError) as missing:
        await owners.account_standing("missing")
    assert missing.value.status_code == 404


async def test_owner_directory_names_an_account_by_its_chosen_or_login_name_never_its_phone():
    def account(**fields):
        return SimpleNamespace(
            **{"user_name": None, "login_name": None, "phone": "+15550100", **fields}
        )

    records = {
        "chosen": account(user_name="Ops Lead", login_name="ops"),
        "login": account(login_name="ops"),
        "phone-only": account(),
    }

    class _Accounts:
        async def get_account(self, user_id):
            return records.get(user_id)

    owners = LocalOwnerDirectory(_Accounts())
    assert await owners.user_name("chosen") == "Ops Lead"
    assert await owners.user_name("login") == "ops"
    assert await owners.user_name("phone-only") == ""
    with pytest.raises(OwnerDirectoryError):
        await owners.user_name("missing")


_REPO = Path(__file__).resolve().parents[2]
#: The Gateway integration's variables: nothing reads or sets them.
_RETIRED_NAME_LIST = (
    "AGENT_AUTH_MODE",
    "AGENT_GATEWAY_SSH_HOST",
    "AGENT_GATEWAY_URL",
    "AGENT_SESSION_REDIRECT_URI",
    "AGENT_WEB_GATEWAY_URL",
    "AGENT_WEB_FEATURE_RAG",
    "GATEWAY_AUTHORIZE_URL",
    "GATEWAY_BASE_URL",
    "GATEWAY_GRANT_BASE_PATH",
    "GATEWAY_GRANT_BINDING_ID",
    "GATEWAY_GRANT_DISPATCH_TOKEN",
    "GATEWAY_ISSUER",
    "GATEWAY_JWKS_URL",
    "IDENTITY_ALLOWED_REDIRECTS",
    "IDENTITY_ISSUER",
    "IDENTITY_JWT_PRIVATE_KEY",
    "IDENTITY_JWT_RETIRING_PUBLIC_KEYS",
    "AGENT_ONCALL_DISPATCH_TOKEN",
    "AGENT_ONCALL_USER_ID",
    "AGENT_GATEWAY_HOSTNAME",
    "AGENT_TUNNEL_SSH_DESTINATION",
    "AGENT_TUNNEL_SSH_KEY",
    "AGENT_TUNNEL_SSH_KNOWN_HOSTS",
    "AGENT_TUNNEL_LISTEN_PORT",
)
_RETIRED_NAMES = re.compile(rf"\b(?:{'|'.join(_RETIRED_NAME_LIST)})\b")
_REMOVED_CODE = re.compile(
    r"\b(?:GatewayClient|GrantClient|LocalModeGateway|LocalModeGrantClient|get_gateway_client"
    r"|get_grant_client|local_mode\(\)|auth_mode\(\))|gateway-tunnel|agent-gateway-tunnel"
)


#: Applied revisions are a dated record: a docstring naming the mode it was
#: written under is history, not configuration an operator reads.
_REVISIONS = _REPO / "apps/backend/migrations/versions"


def _deployment_surfaces() -> list[Path]:
    """Everything a deployment or a release is configured from, and the code that ships."""
    found: list[Path] = []
    for root in (".github/workflows", "deploy", "scripts", "apps/backend"):
        for path in (_REPO / root).rglob("*"):
            if (
                path.is_file()
                and not path.is_relative_to(_REVISIONS)
                and "__pycache__" not in path.parts
                and "egg-info" not in str(path)
                and path.suffix not in {".pyc", ".png"}
            ):
                found.append(path)
    return found


async def test_no_deployment_surface_names_a_retired_variable_or_removed_gateway_code():
    retired_variables: list[str] = []
    removed_code: list[str] = []
    for path in _deployment_surfaces():
        text = path.read_text(errors="replace")
        if _RETIRED_NAMES.search(text):
            retired_variables.append(str(path.relative_to(_REPO)))
        if _REMOVED_CODE.search(text):
            removed_code.append(str(path.relative_to(_REPO)))
    assert (retired_variables, removed_code) == ([], [])


async def test_the_release_smoke_boots_with_what_the_account_system_needs(monkeypatch):
    """The control image's smoke and the release acceptance share this environment."""
    from deploy.release import smoke

    environment = smoke._control_environment("postgresql://smoke@db/agent")
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    config.check_local_configuration()
    assert environment["AGENT_PUBLIC_API_URL"].startswith("https://")
    assert environment["AGENT_LOCAL_SESSION_SECRET"] != environment.get("AGENT_SESSION_SECRET")
