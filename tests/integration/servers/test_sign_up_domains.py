"""Who the domains that need no approval let in: each case signs up, proves its address, signs in.

An administrator lists the domains and chooses the policy over HTTP, so a case holds whatever the
domains are stored in. The last tests are about the list itself.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import LOCAL_SECRET, PASSWORD
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.accounts import config
from cloud_agent.settings import text_setting
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ADMIN_TOKEN = "admin-token-for-tests-0123456789abcdef"
_ADMIN = {"authorization": f"Bearer {_ADMIN_TOKEN}"}
_DOMAINS = "/v1/admin/accounts/signup-domains"


class _Mailer:
    configured = True
    carries_codes = True

    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def send(self, mail: Any) -> bool:
        self.sent.append(mail)
        return True

    def token(self, kind: str) -> str:
        link = next(mail.link for mail in reversed(self.sent) if mail.kind == kind)
        match = re.search(r"#token=([A-Za-z0-9_-]{43})$", link)
        assert match, link
        return match.group(1)


class _Deployment:
    """One control plane with its settings saved, used by an administrator and by visitors."""

    def __init__(self, app: Any, http: AsyncClient) -> None:
        self.app, self.http = app, http
        self.mailer: _Mailer = app.state.services.account_mailer

    async def save(self, **changed: Any) -> None:
        saved = await self.http.put(
            "/admin/agent/settings",
            json={"settings": {f"accounts.{key}": value for key, value in changed.items()}},
            headers=_ADMIN,
        )
        assert saved.status_code == 200, saved.text

    async def list_domains(self, *entries: str) -> None:
        for entry in entries:
            added = await self.http.post(_DOMAINS, json={"domain": entry}, headers=_ADMIN)
            assert added.status_code == 201, added.text

    async def sign_up(self, email: str) -> None:
        """Sign up with an application, up to the mail that proves the address."""
        body = {"email": email, "password": PASSWORD, "use_case": "Thesis", "accepted_tos": True}
        signed_up = await self.http.post("/v1/auth/signup", json=body)
        assert signed_up.status_code == 200, signed_up.text

    async def follow(self, kind: str) -> None:
        followed = await self.http.post(
            "/v1/auth/verify-email", json={"token": self.mailer.token(kind)}
        )
        assert followed.status_code == 200, followed.text

    async def let_in(self, email: str) -> bool:
        """Whether the account may use agents, as its own sign-in says."""
        signed_in = await self.http.post(
            "/v1/auth/login", json={"identifier": email, "password": PASSWORD}
        )
        assert signed_in.status_code == 200, signed_in.text
        return signed_in.json()["agent_access"]["allowed"]


@pytest_asyncio.fixture(name="deployment")
async def _deployment(pool, monkeypatch) -> AsyncIterator[_Deployment]:
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv(config.ENV_WEB_BASE_URL, "https://agents.example/agents")
    monkeypatch.setenv("ADMIN_TOKEN", _ADMIN_TOKEN)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-domain-tests-001")
    config._derived.cache_clear()
    from cloud_agent.app import create_app

    app = create_app()
    storage = Storage(pool)
    use_services(app, storage=storage, account_mailer=_Mailer())
    settings.reset_settings()
    await settings.initialize_settings(storage.settings)
    transport = ASGITransport(app=app, client=("203.0.113.9", 40001))
    async with AsyncClient(transport=transport, base_url="https://test") as http:
        yield _Deployment(app, http)
    settings.reset_settings()


@pytest.mark.parametrize(
    ("listed", "email", "let_in"),
    [
        pytest.param(["lab.edu"], "ada@lab.edu", True, id="the domain"),
        pytest.param(["lab.edu"], "ada@other.edu", False, id="another domain"),
        pytest.param(["lab.edu"], "ada@cs.lab.edu", False, id="a subdomain of the domain"),
        pytest.param(["lab.edu"], "ada@notlab.edu", False, id="a domain that ends like it"),
        pytest.param(["lab.edu"], "ada@lab.edu.evil.org", False, id="a domain that begins like it"),
        pytest.param(["*.lab.edu"], "ada@cs.lab.edu", True, id="a subdomain of the wildcard"),
        pytest.param(["*.lab.edu"], "ada@ai.cs.lab.edu", True, id="a subdomain further down"),
        pytest.param(["*.lab.edu"], "ada@lab.edu", False, id="the bare domain of the wildcard"),
        pytest.param(["*.lab.edu"], "ada@notlab.edu", False, id="one that ends like the wildcard"),
        pytest.param(["lab.edu", "*.lab.edu"], "ada@lab.edu", True, id="both, the domain"),
        pytest.param(["lab.edu", "*.lab.edu"], "ada@cs.lab.edu", True, id="both, a subdomain"),
        pytest.param(["a.edu", "lab.edu", "z.edu"], "ada@lab.edu", True, id="one of several"),
        pytest.param(["lab.edu"], "Ada@LAB.Edu", True, id="capitals in the address"),
        pytest.param(["Lab.EDU"], "ada@lab.edu", True, id="capitals in the entry"),
        pytest.param(["*.Lab.EDU"], "ada@CS.lab.edu", True, id="capitals in both"),
        pytest.param([" lab.edu. "], "ada@lab.edu", True, id="an entry with a space and a dot"),
        pytest.param(["bücher.de"], "ada@bücher.de", True, id="an international domain"),
        pytest.param(["bücher.de"], "ada@xn--bcher-kva.de", True, id="its ASCII address"),
        pytest.param(["xn--bcher-kva.de"], "ada@Bücher.de", True, id="its ASCII entry"),
        pytest.param([], "ada@anywhere.edu", True, id="an empty list"),
    ],
)
async def test_the_policy_lets_in_a_proven_address_of_a_listed_domain(
    deployment: _Deployment, listed: Sequence[str], email: str, let_in: bool
) -> None:
    await deployment.save(approval_policy="domains")
    await deployment.list_domains(*listed)
    await deployment.sign_up(email)
    await deployment.follow("verify_email")
    assert await deployment.let_in(email) is let_in


@pytest.mark.parametrize("listed", [["lab.edu"], []])
async def test_an_administrator_approves_everyone_under_the_manual_policy(
    deployment: _Deployment, listed: Sequence[str]
) -> None:
    await deployment.list_domains(*listed)
    await deployment.sign_up("ada@lab.edu")
    await deployment.follow("verify_email")
    assert await deployment.let_in("ada@lab.edu") is False


@pytest.mark.parametrize(("listed", "let_in"), [(["lab.edu"], False), ([], True)])
async def test_an_address_accepted_unproven_is_let_in_by_an_empty_list_alone(
    deployment: _Deployment, listed: Sequence[str], let_in: bool
) -> None:
    await deployment.save(approval_policy="domains", require_email_verification=False)
    await deployment.list_domains(*listed)
    await deployment.sign_up("ada@lab.edu")
    assert await deployment.let_in("ada@lab.edu") is let_in


@pytest.mark.parametrize(
    ("listed", "first", "then", "let_in"),
    [
        pytest.param("new.edu", "ada@old.edu", "ada@new.edu", True, id="to a listed domain"),
        # Its address was at the domain before the domain was listed.
        pytest.param("old.edu", "ada@old.edu", "ada@new.edu", False, id="from a listed domain"),
    ],
)
async def test_the_address_an_account_has_now_decides(
    deployment: _Deployment, listed: str, first: str, then: str, let_in: bool
) -> None:
    await deployment.list_domains(listed)
    await deployment.sign_up(first)
    await deployment.follow("verify_email")
    assert await deployment.let_in(first) is False
    await deployment.save(approval_policy="domains")
    asked = await deployment.http.post(
        "/v1/auth/account/email", json={"email": then, "password": PASSWORD}
    )
    assert asked.status_code == 200, asked.text
    await deployment.follow("bind_email")
    assert await deployment.let_in(then) is let_in


async def test_a_domain_decides_as_soon_as_it_is_added_or_removed(deployment: _Deployment) -> None:
    await deployment.save(approval_policy="domains")
    await deployment.list_domains("other.edu")
    await deployment.sign_up("ada@lab.edu")
    await deployment.list_domains("lab.edu")
    await deployment.follow("verify_email")
    assert await deployment.let_in("ada@lab.edu") is True

    await deployment.sign_up("ben@lab.edu")
    removed = await deployment.http.delete(f"{_DOMAINS}/lab.edu", headers=_ADMIN)
    assert [one["domain"] for one in removed.json()["domains"]] == ["other.edu"]
    await deployment.follow("verify_email")
    assert await deployment.let_in("ben@lab.edu") is False
    # Who was let in stays in.
    assert await deployment.let_in("ada@lab.edu") is True


@pytest.mark.parametrize(
    ("listed", "code_shown"), [(["lab.edu"], False), (["other.edu"], True), ([], True)]
)
async def test_an_address_that_a_listed_domain_lets_in_is_proven_by_its_link_alone(
    deployment: _Deployment, listed: Sequence[str], code_shown: bool
) -> None:
    await deployment.save(approval_policy="domains")
    await deployment.list_domains(*listed)
    await deployment.sign_up("ada@lab.edu")
    assert bool(deployment.mailer.sent[-1].code) is code_shown


async def _save_elsewhere(pool: Any, **changed: str) -> None:
    """Save as another process does. This one goes on with the settings that it has read."""
    before = {key: text_setting(f"accounts.{key}") for key in changed}
    await Storage(pool).settings.update_settings(
        settings.encode_changes({f"accounts.{key}": value for key, value in changed.items()}),
        actor_id="admin:bo",
        admin_ip="203.0.113.7",
    )
    assert {key: text_setting(f"accounts.{key}") for key in changed} == before != changed


@pytest.mark.parametrize(
    ("before", "then", "email", "let_in"),
    [
        pytest.param("lab.edu, a.edu", "a.edu", "ada@lab.edu", False, id="its domain removed"),
        pytest.param("", "a.edu", "ada@lab.edu", False, id="a first domain listed"),
        pytest.param("a.edu", "a.edu, lab.edu", "ada@lab.edu", True, id="its domain added"),
        pytest.param("a.edu", "", "ada@lab.edu", True, id="the last domain removed"),
    ],
)
async def test_the_list_saved_by_another_process_decides_before_this_one_reads_it_again(
    deployment: _Deployment, pool: Any, before: str, then: str, email: str, let_in: bool
) -> None:
    await deployment.save(approval_policy="domains", signup_domains=before)
    await deployment.sign_up(email)
    await _save_elsewhere(pool, signup_domains=then)
    await deployment.follow("verify_email")
    assert await deployment.let_in(email) is let_in


@pytest.mark.parametrize(("before", "then"), [("domains", "manual"), ("manual", "domains")])
async def test_so_does_the_approval_policy(
    deployment: _Deployment, pool: Any, before: str, then: str
) -> None:
    await deployment.save(approval_policy=before, signup_domains="lab.edu")
    await deployment.sign_up("ada@lab.edu")
    await _save_elsewhere(pool, approval_policy=then)
    await deployment.follow("verify_email")
    assert await deployment.let_in("ada@lab.edu") is (then == "domains")


async def test_a_domain_listed_by_another_process_is_proven_by_the_link_alone(
    deployment: _Deployment, pool: Any
) -> None:
    await deployment.save(approval_policy="domains", signup_domains="a.edu")
    await deployment.sign_up("ada@lab.edu")
    code = deployment.mailer.sent[-1].code
    assert code
    await _save_elsewhere(pool, signup_domains="a.edu, lab.edu")
    refused = await deployment.http.post(
        "/v1/auth/verify-email/code",
        json={"email": "ada@lab.edu", "code": code, "password": PASSWORD},
    )
    assert refused.status_code == 403, refused.text
    await deployment.sign_up("ben@lab.edu")
    assert deployment.mailer.sent[-1].code == ""


async def test_a_domain_that_the_release_before_adds_or_removes_decides_at_once(
    deployment: _Deployment, pool: Any
) -> None:
    await deployment.save(approval_policy="domains", signup_domains="a.edu")
    await deployment.sign_up("ada@lab.edu")
    await pool.execute(
        "INSERT INTO agent_local_signup_domains (domain, is_wildcard, created_by) "
        "VALUES ('lab.edu', FALSE, 'admin:ada')"
    )
    await deployment.follow("verify_email")
    assert await deployment.let_in("ada@lab.edu") is True
    await deployment.sign_up("ben@lab.edu")
    await pool.execute("DELETE FROM agent_local_signup_domains WHERE domain = 'lab.edu'")
    await deployment.follow("verify_email")
    assert await deployment.let_in("ben@lab.edu") is False


@contextlib.asynccontextmanager
async def _settings_away(pool: Any) -> AsyncIterator[None]:
    """While this is open every read of the saved settings fails."""
    await pool.execute("ALTER TABLE agent_settings RENAME TO agent_settings_away")
    try:
        yield
    finally:
        await pool.execute("ALTER TABLE agent_settings_away RENAME TO agent_settings")


@pytest.mark.parametrize("policy", ["manual", "domains"])
async def test_a_link_followed_while_the_policy_cannot_be_read_works_once_it_can(
    deployment: _Deployment, pool: Any, policy: str
) -> None:
    """Nobody is approved by a guess, and neither the link nor the notice of it is lost."""
    await deployment.save(approval_policy=policy, signup_notify_emails="ops@other.edu")
    await deployment.sign_up("ada@lab.edu")
    token = {"token": deployment.mailer.token("verify_email")}
    async with _settings_away(pool):
        with pytest.raises(asyncpg.UndefinedTableError):
            await deployment.http.post("/v1/auth/verify-email", json=token)
    assert "new_application" not in [mail.kind for mail in deployment.mailer.sent]

    followed = await deployment.http.post("/v1/auth/verify-email", json=token)
    assert followed.status_code == 200, followed.text
    assert await deployment.let_in("ada@lab.edu") is (policy == "domains")
    told = [mail.to for mail in deployment.mailer.sent if mail.kind == "new_application"]
    assert told == ([] if policy == "domains" else ["ops@other.edu"])


async def _records(deployment: _Deployment) -> list[dict[str, Any]]:
    """What the audit log says of the domains, oldest first."""
    log = await deployment.http.get("/admin/agent/audit-log", headers=_ADMIN)
    assert log.status_code == 200, log.text
    return [
        entry
        for entry in reversed(log.json()["entries"])
        if "accounts.signup_domains" in entry["details"].get("changes", {})
    ]


async def test_the_audit_log_says_who_added_and_removed_which_domains(
    deployment: _Deployment,
) -> None:
    await deployment.save(signup_domains="lab.edu, a.edu")
    await deployment.list_domains("*.lab.edu")
    removed = await deployment.http.delete(f"{_DOMAINS}/lab.edu?wildcard=true", headers=_ADMIN)
    assert removed.status_code == 200, removed.text
    # The record of a longer list is cut, but not what the save made of it.
    many = [f"{'a' * 40}-{index}.edu" for index in range(200)]
    await deployment.save(signup_domains=", ".join([*many, "zoo.edu"]))
    await deployment.save(signup_domains=", ".join(many))

    records = await _records(deployment)
    assert {(one["action"], one["actor_id"]) for one in records} == {
        ("agent.settings.update", "admin-token")
    }
    # Beside what every save of a setting records, which its history reads.
    assert all(one["details"]["revision"] for one in records)
    changes = [one["details"]["changes"]["accounts.signup_domains"] for one in records]
    assert (changes[0]["previous"], changes[0]["value"]) == ("", "a.edu, lab.edu")
    told = [(change["added"], change["removed"]) for change in changes]
    assert told[:3] == [(["a.edu", "lab.edu"], []), (["*.lab.edu"], []), ([], ["*.lab.edu"])]
    assert (len(told[3][0]), told[3][1]) == (201, ["a.edu", "lab.edu"])
    assert told[4] == ([], ["zoo.edu"])
    # A save of something else says nothing of them.
    await deployment.save(approval_policy="domains")
    assert len(await _records(deployment)) == len(records)


async def test_an_entry_that_is_no_domain_is_refused_by_name(deployment: _Deployment) -> None:
    await deployment.list_domains("lab.edu")
    refused = await deployment.http.put(
        "/admin/agent/settings",
        json={"settings": {"accounts.signup_domains": "lab.edu, @cs.lab.edu"}},
        headers=_ADMIN,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["error"]["message"].endswith(
        "“@cs.lab.edu” is not a domain. Enter a domain such as example.edu or *.example.edu."
    )

    async def answer(method: str, path: str, **given: Any) -> tuple[int, str]:
        said = await deployment.http.request(method, _DOMAINS + path, headers=_ADMIN, **given)
        return said.status_code, said.json()["detail"]["error"]["type"]

    assert await answer("POST", "", json={"domain": "@lab.edu"}) == (400, "invalid_domain")
    assert await answer("POST", "", json={"domain": "LAB.edu"}) == (409, "domain_listed")
    assert await answer("DELETE", "/lab.edu?wildcard=true") == (404, "not_found")
    listed = await deployment.http.get(_DOMAINS, headers=_ADMIN)
    assert [one["domain"] for one in listed.json()["domains"]] == ["lab.edu"]


async def test_domains_added_at_once_are_all_kept(deployment: _Deployment) -> None:
    names = ["a.edu", "b.edu", "c.edu", "d.edu"]
    await asyncio.gather(*(deployment.list_domains(name) for name in names))
    assert text_setting("accounts.signup_domains") == ", ".join(names)
