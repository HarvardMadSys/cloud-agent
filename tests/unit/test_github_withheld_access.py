"""What an owner reads when an organization or a suspended App keeps a repository from them.

GitHub answers the control plane's own HTTP client. Each answer has the form of the real one.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.unit.test_agent_github_app import _client_returning, config as config, keypair as keypair

from cloud_agent.api import config as config_api, source_control as source_control_api
from cloud_agent.api.source_control import _withheld_repositories
from cloud_agent.source_control import entitlement, github_cache
from cloud_agent.source_control.github_app import (
    AppConfig,
    GitHubAppCredentials,
    GitHubAppError,
    InstallationRefused,
)
from cloud_agent.source_control.github_refusals import Withheld, sign_on_address, withheld_by

_SIGN_ON = "https://github.com/orgs/acme/sso"
_SAML = (
    "Resource protected by organization SAML enforcement. You must grant your OAuth token access "
    "to this organization."
)
_ALLOW_LIST = (
    "Although you appear to have the correct authorization credentials, the `acme` organization "
    "has an IP allow list enabled, and 192.0.2.7 is not permitted to access this resource."
)
_SUSPENDED = "This installation has been suspended"


def _refusal(message: str, *, status: int = 403, **headers: str) -> httpx.Response:
    named = {name.replace("_", "-"): value for name, value in headers.items()}
    return httpx.Response(status, headers=named, json={"message": message})


@pytest.fixture()
def connected(monkeypatch, keypair):
    """A user whose connection covers ``acme`` (7) and ``octo`` (8), and what GitHub answers."""
    answers: dict[str, httpx.Response] = {
        "/repos/acme/app/installation": httpx.Response(200, json={"id": 7}),
        "/user/installations/8/repositories": _listed("octo/tool"),
        "/user/installations": _reached({7: 70, 8: 80}),
    }
    _, patched = _client_returning(lambda request: answers[request.url.path])
    monkeypatch.setattr(httpx, "AsyncClient", patched)
    token = SimpleNamespace(value="user-token", ciphertext="c")
    monkeypatch.setattr(entitlement, "user_access_token", AsyncMock(return_value=token))
    grants = [
        {"installation_id": 7, "account_login": "acme"},
        {"installation_id": 8, "account_login": "octo"},
    ]
    store = SimpleNamespace(list_repo_grants=AsyncMock(return_value=grants))
    credentials = GitHubAppCredentials(AppConfig(app_id="12345", private_key=keypair[0]))
    return SimpleNamespace(answers=answers, store=store, credentials=credentials)


def _listed(*names: str, **headers: str) -> httpx.Response:
    entries = [{"full_name": name, "permissions": {"push": True}} for name in names]
    named = {name.replace("_", "-"): value for name, value in headers.items()}
    return httpx.Response(200, headers=named, json={"repositories": entries})


def _reached(accounts: dict[int, int], *left_out: int, person: int | None = None) -> httpx.Response:
    """The user's installations with their accounts' ids, less those of ``left_out``."""
    entries = [
        {"id": one, "account": {"id": id_, "type": "User" if id_ == person else "Organization"}}
        for one, id_ in accounts.items()
    ]
    named = "partial-results; organizations=" + ",".join(map(str, left_out))
    headers = {"x-github-sso": named} if left_out else {}
    return httpx.Response(200, headers=headers, json={"installations": entries})


async def _asked(connected, answer: httpx.Response) -> str:
    connected.answers["/repos/acme/app"] = answer
    with pytest.raises(entitlement.RepoNotAllowed) as refused:
        await entitlement.require_entitled_repo(
            "acme/app",
            "u",
            store=connected.store,
            app_credentials=connected.credentials,
            env={},
        )
    return str(refused.value)


async def test_a_single_sign_on_is_named_with_the_address_to_start_it(connected):
    text = await _asked(
        connected,
        _refusal(_SAML, x_github_sso=f"required; url={_SIGN_ON}?authorization_request=secret"),
    )
    assert "single sign-on" in text
    assert f"Sign in at {_SIGN_ON} and then connect GitHub again" in text
    assert "secret" not in text


async def test_an_allow_list_is_named_without_the_servers_address(connected):
    text = await _asked(connected, _refusal(_ALLOW_LIST))
    assert "'acme' opens 'acme/app' only to the addresses on its IP allow list" in text
    assert "192.0.2.7" not in text


async def test_a_refusal_without_a_reason_reads_as_before(connected):
    text = await _asked(connected, _refusal("Not Found", status=404))
    assert "sign-on" not in text
    assert "allow list" not in text


async def test_a_rate_limit_is_an_outage_whatever_else_the_answer_says(connected):
    connected.answers["/repos/acme/app"] = _refusal(
        _SAML, x_github_sso="required", x_ratelimit_remaining="0", retry_after="60"
    )
    with pytest.raises(entitlement.RepoAccessUnavailable):
        await entitlement.require_entitled_repo(
            "acme/app",
            "u",
            store=connected.store,
            app_credentials=connected.credentials,
            env={},
        )


async def test_a_projects_chat_reads_the_reason_too(connected):
    text = await _asked(connected, _refusal(_ALLOW_LIST))
    told = entitlement.project_refusal(entitlement.RepoWithheld(text), "site")
    assert isinstance(told, entitlement.RepoWithheld)
    assert str(told).startswith(text)


@pytest.mark.parametrize(
    "address",
    [
        "https://github.com.example.com/orgs/acme/sso",
        "https://github.com@example.com/orgs/acme/sso",
        "http://github.com/orgs/acme/sso",
        "https://github.com/orgs/acme/sso/../../../login",
        "https://github.com/orgs/acme/sso?x=1 https://example.com",
        "https://github.com/orgs/acme%2f..%2fevil/sso",
        "https://github.com/orgs/-acme/sso",
        "https://github.com/login",
        "javascript:alert(1)",
        "",
    ],
)
def test_no_other_address_is_taken_from_github(address):
    refusal = _refusal(_SAML, x_github_sso=f"required; url={address}")
    assert withheld_by(refusal) == Withheld("single_sign_on")


def test_only_an_organizations_name_makes_an_address():
    assert sign_on_address("acme") == _SIGN_ON
    assert sign_on_address("Installation 7") is None
    assert sign_on_address("acme/../x") is None


async def _list(connected) -> entitlement.ListedRepositories:
    return await entitlement.list_repositories(
        "u", store=connected.store, app_credentials=connected.credentials, env={}
    )


@pytest.mark.parametrize(
    ("answer", "names", "reason"),
    [
        (
            _listed("acme/open", x_github_sso="partial-results; organizations=70"),
            ["acme/open", "octo/tool"],
            "single_sign_on",
        ),
        (_refusal(_SAML, x_github_sso="required"), ["octo/tool"], "single_sign_on"),
        (_refusal(_ALLOW_LIST), ["octo/tool"], "ip_allow_list"),
        (_refusal(_SUSPENDED), ["octo/tool"], "app_suspended"),
    ],
    ids=["partial", "sign-on", "allow-list", "suspended"],
)
async def test_a_list_that_an_organization_cuts_is_not_called_complete(
    connected, answer, names, reason
):
    connected.answers["/user/installations/7/repositories"] = answer
    listed = await _list(connected)
    assert listed.names == names
    assert not listed.complete
    assert listed.withheld == (Withheld(reason, "acme"),)
    [told] = _withheld_repositories(listed, connected.credentials)
    assert (told.organization, told.reason) == ("acme", reason)
    assert told.sign_on_url == (_SIGN_ON if reason == "single_sign_on" else None)

    # The user signed in, or the organization changed its list. The next look finds it.
    connected.answers["/user/installations/7/repositories"] = _listed("acme/app")
    connected.credentials.retry_listing("u")
    assert await _list(connected) == entitlement.ListedRepositories(["acme/app", "octo/tool"])


async def test_an_organization_left_out_of_the_connection_is_told_without_a_name(connected):
    """A connection made without its sign-on has no installation of it to ask about."""
    connected.answers["/user/installations/7/repositories"] = _listed("acme/app")
    connected.answers["/user/installations"] = _reached({7: 70, 8: 80}, 90)
    listed = await _list(connected)
    assert listed.names == ["acme/app", "octo/tool"]
    assert not listed.complete
    assert listed.withheld == (Withheld("single_sign_on"),)
    [told] = _withheld_repositories(listed, connected.credentials)
    assert (told.organization, told.sign_on_url) == (None, None)


async def test_it_is_told_to_a_user_with_no_installation_at_all(connected):
    connected.store.list_repo_grants.return_value = []
    connected.answers["/user/installations"] = _reached({}, 90)
    assert (await _list(connected)).withheld == (Withheld("single_sign_on"),)

    connected.answers["/user/installations"] = _reached({})
    connected.credentials.retry_listing("u")
    assert await _list(connected) == entitlement.ListedRepositories([])


async def test_an_installation_is_not_marked_for_another_organization(connected):
    """A list that lacks another organization's repositories has all of its own."""
    cut = "partial-results; organizations=70"
    connected.answers["/user/installations/7/repositories"] = _listed(x_github_sso=cut)
    connected.answers["/user/installations/8/repositories"] = _listed("octo/a", x_github_sso=cut)
    listed = await _list(connected)
    assert listed.names == ["octo/a"]
    assert listed.withheld == (Withheld("single_sign_on", "acme"),)


async def test_a_saved_installation_that_github_leaves_out_is_told_once(connected):
    cut = "partial-results; organizations=70"
    connected.answers["/user/installations/7/repositories"] = _listed(x_github_sso=cut)
    connected.answers["/user/installations"] = _reached({8: 80}, 70)
    assert (await _list(connected)).withheld == (Withheld("single_sign_on", "acme"),)


async def test_an_outage_elsewhere_is_told_before_what_is_withheld(connected):
    connected.answers["/user/installations/7/repositories"] = _refusal(_ALLOW_LIST)
    connected.answers["/user/installations/8/repositories"] = httpx.Response(503)
    listed = await _list(connected)
    assert not listed.complete
    assert listed.withheld == ()


async def test_an_installation_the_user_lost_lists_nothing_as_before(connected):
    connected.answers["/user/installations/7/repositories"] = _refusal("Not Found", status=404)
    assert await _list(connected) == entitlement.ListedRepositories(["octo/tool"])


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(502),
        _refusal("API rate limit exceeded", x_ratelimit_remaining="0", x_ratelimit_reset="1"),
        _refusal("You have exceeded a secondary rate limit", retry_after="60"),
        httpx.Response(200, text="<html>"),
    ],
    ids=["outage", "rate-limit", "secondary-limit", "other-form"],
)
async def test_the_list_of_installations_does_not_decide_whether_the_repositories_are_whole(
    connected, caplog, answer
):
    connected.answers["/user/installations/7/repositories"] = _listed("acme/app")
    connected.answers["/user/installations"] = answer
    assert await _list(connected) == entitlement.ListedRepositories(["acme/app", "octo/tool"])
    assert "agent_github_installations_unavailable" in caplog.text


async def test_a_user_without_an_installation_is_not_told_of_an_outage(connected):
    """Their page asks them to give the App access, and offers a temporary workspace."""
    connected.store.list_repo_grants.return_value = []
    connected.answers["/user/installations"] = httpx.Response(502)
    assert await _list(connected) == entitlement.ListedRepositories([])


async def test_a_late_list_of_installations_does_not_hold_the_repositories_back(
    connected, monkeypatch, caplog
):
    # The wait has to end within that of either page, or it shows no repository at all.
    assert (
        min(config_api._LISTING_WAIT_S, source_control_api._PAGE_LISTING_WAIT_S)
        > entitlement._REACHED_WAIT_S
    )
    monkeypatch.setattr(entitlement, "_REACHED_WAIT_S", 0.02)
    connected.answers["/user/installations/7/repositories"] = _listed("acme/app")

    async def never(_token: str) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(connected.credentials, "reached_installations", never)
    async with asyncio.timeout(5):
        listed = await _list(connected)
    assert listed == entitlement.ListedRepositories(["acme/app", "octo/tool"])
    assert "agent_github_installations_unavailable" in caplog.text


async def test_a_refusal_is_told_by_name_without_the_list_of_installations(connected):
    connected.answers["/user/installations"] = httpx.Response(502)
    connected.answers["/user/installations/7/repositories"] = _refusal(
        _SAML, x_github_sso="required"
    )
    assert (await _list(connected)).withheld == (Withheld("single_sign_on", "acme"),)


async def test_a_cut_list_has_no_name_while_its_account_is_not_known(connected):
    """GitHub may give a person's own installation the ids of their organizations."""
    connected.answers["/user/installations"] = httpx.Response(502)
    connected.answers["/user/installations/7/repositories"] = _listed(
        "acme/open", x_github_sso="partial-results; organizations=90"
    )
    listed = await _list(connected)
    assert listed.names == ["acme/open", "octo/tool"]
    assert listed.withheld == (Withheld("single_sign_on"),)


@pytest.mark.parametrize(
    "answer",
    [
        _listed("octo/tool", x_github_sso="partial-results"),
        _listed("octo/tool", x_github_sso="partial-results; organizations=80"),
        _listed("octo/tool", x_github_sso="partial-results; organizations=90"),
        _refusal(_SAML, x_github_sso="required"),
    ],
    ids=["no-ids", "its-own-id", "another-id", "refusal"],
)
async def test_a_personal_account_is_never_marked_for_single_sign_on(connected, answer):
    connected.answers["/user/installations"] = _reached({7: 70, 8: 80}, person=80)
    connected.answers["/user/installations/7/repositories"] = _listed("acme/app")
    connected.answers["/user/installations/8/repositories"] = answer
    listed = await _list(connected)
    assert "octo" not in {withheld.organization for withheld in listed.withheld}
    assert "acme/app" in listed.names


async def test_a_suspended_app_on_a_personal_account_is_still_told(connected):
    connected.answers["/user/installations"] = _reached({7: 70, 8: 80}, person=80)
    connected.answers["/user/installations/7/repositories"] = _listed("acme/app")
    connected.answers["/user/installations/8/repositories"] = _refusal(_SUSPENDED)
    assert (await _list(connected)).withheld == (Withheld("app_suspended", "octo"),)


@pytest.fixture()
def clock(monkeypatch):
    """The seconds that the kept answers go by."""
    now = SimpleNamespace(seconds=1_000.0)
    monkeypatch.setattr(github_cache, "time", SimpleNamespace(monotonic=lambda: now.seconds))
    return now


async def test_a_list_that_lacks_only_withheld_repositories_is_kept_like_a_whole_one(
    connected, clock, monkeypatch
):
    connected.answers["/user/installations/7/repositories"] = _refusal(_ALLOW_LIST)
    first = await _list(connected)
    assert first.withheld

    ask = AsyncMock(side_effect=AssertionError("the kept answer is good for a minute"))
    with monkeypatch.context() as kept:
        kept.setattr(connected.credentials, "reached_installations", ask)
        kept.setattr(connected.credentials, "writable_repositories_for_user", ask)
        clock.seconds += 45
        assert await _list(connected) == first

    # After it, the page shows that answer while GitHub is slow, and waits for the next one.
    clock.seconds += 30
    asked = asyncio.Event()

    async def slow(_token: str) -> None:
        asked.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(connected.credentials, "reached_installations", slow)
    shown = await entitlement.list_repositories(
        "u", store=connected.store, app_credentials=connected.credentials, env={}, wait_s=0.02
    )
    assert asked.is_set()
    assert shown == entitlement.ListedRepositories(
        ["octo/tool"], complete=False, reading=True, withheld=first.withheld
    )
    await connected.credentials.listings.aclose()


@pytest.mark.parametrize("way", ["connected-again", "refreshed"])
async def test_signing_in_to_the_organization_shows_its_repositories_at_once(connected, way):
    connected.answers["/user/installations"] = _reached({8: 80}, 70)
    connected.answers["/user/installations/7/repositories"] = _refusal(
        _SAML, x_github_sso="required"
    )
    assert (await _list(connected)).withheld
    connected.answers["/user/installations"] = _reached({7: 70, 8: 80})
    connected.answers["/user/installations/7/repositories"] = _listed("acme/app")
    if way == "refreshed":
        connected.credentials.retry_listing("u")
    else:
        connected.credentials.forget_user("u")
    assert await _list(connected) == entitlement.ListedRepositories(["acme/app", "octo/tool"])


async def test_a_refresh_keeps_a_whole_answer(connected):
    connected.answers["/user/installations/7/repositories"] = _listed("acme/app")
    whole = await _list(connected)
    connected.answers.clear()
    connected.credentials.retry_listing("u")
    assert await _list(connected) == whole


def _minting(monkeypatch, config, answer: httpx.Response) -> GitHubAppCredentials:
    def github(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": 7}) if request.method == "GET" else answer

    _, patched = _client_returning(github)
    monkeypatch.setattr(httpx, "AsyncClient", patched)
    return GitHubAppCredentials(config)


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (_refusal(_SUSPENDED), "The GitHub App is suspended for 'acme'"),
        (_refusal(_ALLOW_LIST), "IP allow list"),
        (
            _refusal("The permissions requested are not granted to this installation.", status=422),
            "approve the permissions it asks for",
        ),
        (
            _refusal("Resource not accessible by integration"),
            "approve the permissions it asks for",
        ),
    ],
    ids=["suspended", "allow-list", "permissions", "integration"],
)
async def test_a_token_that_github_refuses_for_good_is_settled(monkeypatch, config, answer, said):
    credentials = _minting(monkeypatch, config, answer)
    with pytest.raises(InstallationRefused) as refused:
        await credentials.token_for("acme/app", permissions={"contents": "read"})
    assert said in str(refused.value)
    assert isinstance(refused.value.__cause__, GitHubAppError), "what GitHub said, for the logs"
    assert "192.0.2.7" not in str(refused.value)


@pytest.mark.parametrize(
    "answer",
    [
        _refusal("API rate limit exceeded", x_ratelimit_remaining="0", x_ratelimit_reset="1"),
        _refusal("You have exceeded a secondary rate limit", retry_after="60"),
        _refusal("Bad credentials", status=401),
        _refusal("Service Unavailable", status=503),
        httpx.Response(403, text="<html>blocked by a proxy</html>"),
        httpx.Response(403, json=["not", "GitHub"]),
        _refusal("Forbidden"),
        _refusal("You have triggered an abuse detection mechanism."),
        _refusal("Validation Failed", status=422),
    ],
    ids=[
        "rate-limit",
        "secondary-limit",
        "signature",
        "outage",
        "proxy",
        "other-json",
        "forbidden",
        "abuse",
        "validation",
    ],
)
async def test_a_token_that_a_later_try_may_get_is_not_settled(monkeypatch, config, answer):
    credentials = _minting(monkeypatch, config, answer)
    with pytest.raises(GitHubAppError) as failed:
        await credentials.token_for("acme/app", permissions={"contents": "read"})
    assert not isinstance(failed.value, InstallationRefused)
