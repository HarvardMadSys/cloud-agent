"""The admin Overview's security checklist, read-only.

Each check reads what the control plane already holds: its saved settings,
its own environment and the audit trail. The checks, in the order the card
lists them, and when each fails:

- ``signup``: public sign-up is on. Failed when anyone who signs up gets
  agent use without an administrator (the ``domains`` approval policy with an
  empty domain list, or a sign-in provider that approves the accounts it
  creates); a warning while sign-up is on and new accounts still wait, or
  only the listed domains are approved.
- ``captcha``: public sign-up is on and no Turnstile secret key is saved, so
  the sign-up forms check nothing beyond the rate limits. Failed. Passed while
  sign-up is off. It also says whether the site key is saved, so the card can
  link to whichever of the two keys is empty.
- ``alert_webhook``: no alert webhook, so queue and server alerts reach only
  the logs. A warning.
- ``status_page``: no status page link, so people have nowhere to look during
  an outage. A warning.
- ``admin_token_use``: the shared ``ADMIN_TOKEN`` wrote audit entries in the
  last :data:`ADMIN_TOKEN_WINDOW`; they name no person. A warning.
- ``weak_credentials``: a credential the control plane reports at startup as
  shorter than :data:`~cloud_agent.settings.MINIMUM_CREDENTIAL_BYTES`
  (:func:`~cloud_agent.settings.weak_credentials`). Failed.

Missing required setup (the web app URL, the sandbox manager credential and
the rest of :func:`cloud_agent.settings.setup_status`) is not repeated here:
the setup notice above every admin page already names it.

Nothing returned is a secret, and no check says more about one than whether
it is set, except that a credential shorter than the minimum is named.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal, Protocol

from fastapi import APIRouter, Depends, Response

from cloud_agent.accounts.captcha import captcha_checked, site_key
from cloud_agent.accounts.config import signup_flag_enabled
from cloud_agent.accounts.policy import approval_policy
from cloud_agent.api.deps import ENV_ADMIN_TOKEN, get_storage, require_store, verify_admin_access
from cloud_agent.application.sign_in_provider import approves_new_accounts, offered_provider
from cloud_agent.schemas import (
    AdminSecurityChecks,
    AdminTokenSecurityCheck,
    CaptchaSecurityCheck,
    SettingSecurityCheck,
    SignupSecurityCheck,
    WeakCredentialsSecurityCheck,
)
from cloud_agent.settings import (
    ALERT_WEBHOOK_SETTING,
    MINIMUM_CREDENTIAL_BYTES,
    text_setting,
    weak_credentials,
)

if TYPE_CHECKING:
    from cloud_agent.ports.accounts import SignupDomain
    from cloud_agent.ports.admin_queries import AdminOverviewQueries
    from cloud_agent.schemas.admin_security_checks import SecurityCheckStatus

#: How far back the shared token's audit entries are counted.
ADMIN_TOKEN_WINDOW = timedelta(days=7)

#: The status page link the header and the outage notice show.
STATUS_PAGE_SETTING = "site.status_url"


class _SignupDomains(Protocol):
    async def list_signup_domains(self) -> list[SignupDomain]:
        """Every allowed signup domain."""
        ...


class _ChecklistStorage(Protocol):
    """The capabilities this module reaches the storage layer for."""

    admin_overview: AdminOverviewQueries
    local_accounts: _SignupDomains


def _checklist_storage(store: _ChecklistStorage | None = Depends(get_storage)) -> _ChecklistStorage:
    """The storage layer, or 503."""
    return require_store(store)


def _no_store(response: Response) -> None:
    """Settings and the trail change at any time; never cache what they say."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent/overview/security-checks",
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


def _signup(signup_open: bool, signup_domains: int) -> SignupSecurityCheck:
    approval = approval_policy()
    provider_approves = offered_provider() is not None and approves_new_accounts()
    anyone = (approval == "domains" and signup_domains == 0) or provider_approves
    status: SecurityCheckStatus = "passed" if not signup_open else "failed" if anyone else "warning"
    return SignupSecurityCheck(
        id="signup",
        status=status,
        signup_open=signup_open,
        approval="domains" if approval == "domains" else "manual",
        signup_domains=signup_domains,
        provider_approves=provider_approves,
    )


def _captcha(signup_open: bool) -> CaptchaSecurityCheck:
    configured = captcha_checked()
    return CaptchaSecurityCheck(
        id="captcha",
        status="failed" if signup_open and not configured else "passed",
        signup_open=signup_open,
        configured=configured,
        site_key_set=bool(site_key()),
    )


def _setting(check: Literal["alert_webhook", "status_page"], key: str) -> SettingSecurityCheck:
    configured = bool(text_setting(key).strip())
    return SettingSecurityCheck(
        id=check,
        status="passed" if configured else "warning",
        setting=key,
        configured=configured,
    )


def _admin_token(
    actions: int, latest_at: datetime | None, since: datetime
) -> AdminTokenSecurityCheck:
    return AdminTokenSecurityCheck(
        id="admin_token_use",
        status="warning" if actions else "passed",
        token_set=bool((os.environ.get(ENV_ADMIN_TOKEN) or "").strip()),
        actions=actions,
        latest_at=latest_at,
        since=since,
    )


def _weak_credentials() -> WeakCredentialsSecurityCheck:
    short = weak_credentials()
    return WeakCredentialsSecurityCheck(
        id="weak_credentials",
        status="failed" if short else "passed",
        credentials=short,
        minimum_bytes=MINIMUM_CREDENTIAL_BYTES,
    )


@router.get("", response_model=AdminSecurityChecks)
async def get_security_checks(
    store: _ChecklistStorage = Depends(_checklist_storage),
) -> AdminSecurityChecks:
    """Each check's status, and the facts the Overview words it with."""
    now = datetime.now(UTC)
    since = now - ADMIN_TOKEN_WINDOW
    signup_open = signup_flag_enabled()
    domains = await store.local_accounts.list_signup_domains()
    actions, latest_at = await store.admin_overview.shared_token_actions(since=since)
    return AdminSecurityChecks(
        generated_at=now,
        checks=[
            _signup(signup_open, len(domains)),
            _captcha(signup_open),
            _setting("alert_webhook", ALERT_WEBHOOK_SETTING),
            _setting("status_page", STATUS_PAGE_SETTING),
            _admin_token(actions, latest_at, since),
            _weak_credentials(),
        ],
    )
