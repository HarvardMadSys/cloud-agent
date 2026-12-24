"""Which account mail is still to be sent when a later attempt comes, on real Postgres."""

from __future__ import annotations

from typing import get_args

import pytest
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account

from cloud_agent.accounts import config, tokens
from cloud_agent.accounts.mail import AccountMail, MailKind
from cloud_agent.application.accounts import LocalAccountFlows
from cloud_agent.ports.accounts import EmailTokenPurpose
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_EMAIL = "Person@Bücher.de"
_NEW_EMAIL = "new@school.edu"
_LINKS: dict[MailKind, EmailTokenPurpose] = {
    "verify_email": "verify_email",
    "reset_password": "reset_password",
    "account_exists": "reset_password",
    "bind_email": "bind_email",
}
#: What the account is when each other kind is mailed: verified or not, and its application.
_NOTICES: dict[MailKind, str | None] = {
    "approved": "approved",
    "rejected": "pending",
    "new_application": "pending",
    "password_changed": None,
    "email_changed": None,
    "account_deleted": None,
    "account_reclaimed": None,
}


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


@pytest.fixture
def storage(pool):
    return Storage(pool)


class _Outbox(LocalAccountFlows):
    """The flows, with their mail kept unsent."""

    def __init__(self, storage: Storage) -> None:
        self.mails: list[AccountMail] = []
        super().__init__(
            storage.local_accounts, web_base_url=lambda: "https://x", send=self.mails.append
        )

    async def link_mail(self, account_id: str, kind: MailKind) -> AccountMail:
        if kind == "bind_email":
            await self.mail_token(account_id, _NEW_EMAIL, kind, pending_normalized=_NEW_EMAIL)
        else:
            await self.mail_token(account_id, _EMAIL, kind)
        return self.mails[-1]

    async def notice(self, account_id: str, kind: MailKind) -> AccountMail:
        others = {"new_application": "admin@school.edu", "email_changed": "previous@school.edu"}
        self.send(AccountMail(kind=kind, to=others.get(kind, _EMAIL)), account_id)
        return self.mails[-1]


async def _due(mail: AccountMail) -> bool:
    assert mail.due is not None
    return await mail.due()


async def _erase(storage: Storage, account_id: str) -> None:
    account = await storage.local_accounts.get_account(account_id)
    if account.status != "deleted":
        await act(storage, account_id, "delete")
    await finish_termination(storage, account_id)
    await storage.local_accounts.erase_account(
        account_id=account_id, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )


async def test_every_kind_and_every_token_is_covered_here():
    assert {*_LINKS, *_NOTICES, "broadcast"} == set(get_args(MailKind))
    assert set(_LINKS.values()) == set(get_args(EmailTokenPurpose))


@pytest.mark.parametrize("newer", _LINKS)
@pytest.mark.parametrize("older", _LINKS)
async def test_a_link_is_due_until_a_newer_one_voids_it(storage, older, newer):
    account_id = await make_account(storage, _EMAIL, verified=False)
    outbox = _Outbox(storage)
    first = await outbox.link_mail(account_id, older)
    token = first.link.partition("#token=")[2]
    opened = await storage.local_accounts.open_email_token(
        token_hash=tokens.email_token_hash(token)
    )
    assert opened == (_LINKS[older], account_id)
    assert await _due(first)
    second = await outbox.link_mail(account_id, newer)
    assert await _due(second)
    assert await _due(first) is (_LINKS[older] != _LINKS[newer])


async def test_a_second_sign_up_voids_the_verification_link(storage):
    outbox = _Outbox(storage)
    await outbox.sign_up(_EMAIL, "Correct1Horse")
    await outbox.sign_up(_EMAIL, "Correct1Horse")
    assert [mail.kind for mail in outbox.mails] == ["verify_email", "account_exists"]
    assert [await _due(mail) for mail in outbox.mails] == [False, True]


async def test_a_link_that_was_followed_is_not_due(storage):
    account_id = await make_account(storage, _EMAIL, verified=False)
    outbox = _Outbox(storage)
    mail = await outbox.link_mail(account_id, "verify_email")
    await outbox.redeem_email_link(mail.link.partition("#token=")[2])
    assert not await _due(mail)


@pytest.mark.parametrize("kind", [*_LINKS, *_NOTICES])
async def test_nothing_about_an_erased_account_is_due(storage, kind):
    account_id = await make_account(storage, _EMAIL, admission=_NOTICES.get(kind))
    if kind == "rejected":
        await act(storage, account_id, "reject", reason="no")
    if kind == "account_deleted":
        await act(storage, account_id, "delete")
    outbox = _Outbox(storage)
    write = outbox.link_mail if kind in _LINKS else outbox.notice
    mail = await write(account_id, kind)
    assert await _due(mail)
    await _erase(storage, account_id)
    assert not await _due(mail)


@pytest.mark.parametrize("kind", ["verify_email", "reset_password", "approved", "password_changed"])
async def test_mail_to_an_address_the_account_gave_up_is_not_due(storage, kind):
    account_id = await make_account(storage, _EMAIL, admission="approved")
    outbox = _Outbox(storage)
    write = outbox.link_mail if kind in _LINKS else outbox.notice
    mail = await write(account_id, kind)
    assert await _due(mail)
    binding = await outbox.link_mail(account_id, "bind_email")
    await outbox.redeem_email_link(binding.link.partition("#token=")[2])
    assert not await _due(mail)
    changed = outbox.mails[-1]
    assert (changed.kind, await _due(changed)) == ("email_changed", True)


@pytest.mark.parametrize(
    ("kind", "admission", "action"),
    [
        ("approved", "approved", "revoke"),
        ("new_application", "pending", "approve"),
        ("new_application", "pending", "reject"),
    ],
)
async def test_a_decision_that_has_changed_since_is_not_mailed(storage, kind, admission, action):
    account_id = await make_account(storage, _EMAIL, admission=admission)
    mail = await _Outbox(storage).notice(account_id, kind)
    assert await _due(mail)
    await act(storage, account_id, action, reason="changed")
    assert not await _due(mail)
