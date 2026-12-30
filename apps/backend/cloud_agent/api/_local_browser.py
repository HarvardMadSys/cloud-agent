"""Signing accounts in and out of a browser.

Adapted from HybridInference ``auth/browser_sessions.py`` at
``8b49872d1dcbed5c4bc8132b026b6740c3437aa7`` (MIT License, Copyright (c) 2026
Harvard SEAS). One cookie per browser names a browser session holding several
accounts, one of them active.

Every sign-in rotates the cookie's value, against sign-in fixation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.accounts import tokens
from cloud_agent.accounts.config import local_session_ttl_s
from cloud_agent.accounts.device_cookie import remember_device
from cloud_agent.accounts.session_cookie import (
    expire_local_session_cookies,
    presented_local_token,
    set_local_session_cookie,
)
from cloud_agent.api._local_auth import required_storage
from cloud_agent.api.deps import bearer_token
from cloud_agent.application.accounts.accounts import identifier_key
from cloud_agent.domain.account_records import BrowserFull

if TYPE_CHECKING:
    from fastapi import Request, Response

    from cloud_agent.application.accounts.accounts import SignedIn
    from cloud_agent.domain.account_records import BrowserState
    from cloud_agent.domain.accounts import AccountRecord

MAX_ACCOUNTS_PER_BROWSER = 5


async def current_browser(request: Request) -> BrowserState | None:
    """The live browser the request's cookie names, read once per request."""
    kept = getattr(request.state, "local_browser", None)
    if kept is not None:
        return kept
    value = presented_local_token(
        request.cookies, bearer_token(request.headers.get("authorization"))
    )
    if not tokens.looks_like_session_token(value):
        return None
    assert value is not None
    browser = await required_storage(request).local_accounts.browser_state(
        tokens.browser_hash(value)
    )
    request.state.local_browser = browser
    return browser


async def prepare_sign_in(request: Request, account_id: str | None) -> BrowserState | None:
    """The browser a sign-in joins, refused if it is full of other accounts."""
    browser = await current_browser(request)
    if (
        browser is not None
        and browser.member(account_id) is None
        and len(browser.accounts) >= MAX_ACCOUNTS_PER_BROWSER
    ):
        raise BrowserFull(MAX_ACCOUNTS_PER_BROWSER)
    return browser


async def joinable_browser(request: Request, signed_in: SignedIn) -> BrowserState | None:
    """The browser a sign-in that just succeeded joins; a refusal ends its session."""
    try:
        return await prepare_sign_in(request, signed_in.account.id)
    except BrowserFull:
        await required_storage(request).local_accounts.revoke_session(
            tokens.session_hash(signed_in.token), reason="browser_full"
        )
        raise


async def complete_sign_in(
    request: Request,
    response: Response,
    browser: BrowserState | None,
    signed_in: SignedIn,
    *,
    password_identifiers: list[str] | None = None,
) -> None:
    """Add a fresh session to the browser as its active account, and set the cookie.

    A browser that ended meanwhile is replaced. One that filled meanwhile refuses,
    and the session just opened is revoked.
    """
    accounts = required_storage(request).local_accounts
    new_token = tokens.new_browser_token()
    attached = False
    if browser is not None:
        try:
            attached = await accounts.attach_browser_account(
                browser_id=browser.id,
                account_id=signed_in.account.id,
                session_id=signed_in.session_id,
                max_accounts=MAX_ACCOUNTS_PER_BROWSER,
                new_token_hash=tokens.browser_hash(new_token),
                ttl_s=local_session_ttl_s(),
            )
        except BrowserFull:
            await accounts.revoke_session(
                tokens.session_hash(signed_in.token), reason="browser_full"
            )
            raise
    if not attached:
        browser_id = tokens.new_session_id()
        await accounts.create_browser(
            browser_id=browser_id,
            token_hash=tokens.browser_hash(new_token),
            ttl_s=local_session_ttl_s(),
        )
        await accounts.attach_browser_account(
            browser_id=browser_id,
            account_id=signed_in.account.id,
            session_id=signed_in.session_id,
            max_accounts=MAX_ACCOUNTS_PER_BROWSER,
            new_token_hash=tokens.browser_hash(new_token),
            ttl_s=local_session_ttl_s(),
        )
    set_local_session_cookie(response, new_token)
    if password_identifiers:
        remember_device(response, password_identifiers, request.cookies)


def device_identifiers(account: AccountRecord) -> list[str]:
    """The sign-in limiter's keys of an account's password identifiers."""
    return [identifier_key(value) for value in (account.email, account.login_name) if value]


async def sign_out_of_browser(
    request: Request, response: Response, browser: BrowserState, account_id: str
) -> int:
    """Sign one account out of the browser; how many remain. The cookie goes with the last."""
    remaining = await required_storage(request).local_accounts.detach_browser_account(
        browser_id=browser.id, account_id=account_id
    )
    if not remaining:
        expire_local_session_cookies(response)
    return remaining or 0
