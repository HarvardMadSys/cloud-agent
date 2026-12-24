"""Whether a message about an account is still to be sent, asked just before each attempt.

Minutes can pass between the request and a later attempt. By then a newer link may have voided
this one, or the account may be erased, and none of its data may be mailed any more.
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, assert_never

from cloud_agent.accounts import tokens
from cloud_agent.accounts.mail import mail_address

if TYPE_CHECKING:
    from cloud_agent.accounts.mail import AccountMail
    from cloud_agent.ports.accounts import LocalAccountRepository


def while_due(accounts: LocalAccountRepository, mail: AccountMail, account_id: str) -> AccountMail:
    """``mail``, which is about ``account_id``, sent only while that account calls for it."""
    return replace(mail, due=partial(_is_due, accounts, mail, account_id))


async def _is_due(accounts: LocalAccountRepository, mail: AccountMail, account_id: str) -> bool:
    account = await accounts.get_account(account_id)
    if account is None or account.erased_at is not None:
        return False
    deleted = account.status == "deleted"
    its_address = account.email is not None and mail_address(account.email) == mail.to
    match mail.kind:
        case "verify_email" | "reset_password" | "account_exists":
            return not deleted and its_address and await _link_works(accounts, mail, account_id)
        case "bind_email":  # To an address the account does not have yet.
            return not deleted and await _link_works(accounts, mail, account_id)
        case "approved" | "rejected":
            return not deleted and its_address and account.admission_status == mail.kind
        case "new_application":  # To an administrator.
            return not deleted and account.admission_status == "pending"
        case "password_changed" | "account_reclaimed" | "broadcast":
            return not deleted and its_address
        case "email_changed":  # To the address the account had before.
            return not deleted
        case "account_deleted":
            return deleted and its_address
        case _:
            assert_never(mail.kind)


async def _link_works(accounts: LocalAccountRepository, mail: AccountMail, account_id: str) -> bool:
    token = mail.link.partition("#token=")[2]
    opened = await accounts.open_email_token(token_hash=tokens.email_token_hash(token))
    return opened is not None and opened[1] == account_id
