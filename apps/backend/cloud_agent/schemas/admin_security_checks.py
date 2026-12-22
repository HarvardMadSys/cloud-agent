"""The admin Overview's security checklist: each check's status and the facts behind it.

Every fact is a switch, a count, a time or a name. No check carries a secret
or says more about one than whether it is set, except ``weak_credentials``,
which names a credential shorter than the minimum length, never its value
or its length.
"""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Literal

from pydantic import BaseModel, Field

#: ``passed``: nothing to do. ``warning``: worth a look, and may be intended.
#: ``failed``: a risk to fix.
SecurityCheckStatus = Literal["passed", "warning", "failed"]


class SignupSecurityCheck(BaseModel):
    """Whether anyone may create an account, and who still waits for an administrator."""

    id: Literal["signup"]
    status: SecurityCheckStatus
    signup_open: bool = Field(description="Public sign-up (``accounts.signup_enabled``) is on.")
    approval: Literal["manual", "domains"] = Field(
        description="``accounts.approval_policy``: who is approved without an administrator."
    )
    signup_domains: int = Field(
        description=(
            "How many domains the signup domain list holds. Under ``domains`` an empty list "
            "approves every verified account."
        )
    )
    provider_approves: bool = Field(
        description=(
            "The sign-in provider is offered and approves the accounts it creates at once "
            "(``sign_in_provider.approve_new_accounts``)."
        )
    )


class CaptchaSecurityCheck(BaseModel):
    """Whether sign-up forms are checked by a captcha while sign-up is open."""

    id: Literal["captcha"]
    status: SecurityCheckStatus
    signup_open: bool
    configured: bool = Field(
        description="A Turnstile secret key is saved, so sign-up and phone codes check a captcha."
    )
    site_key_set: bool = Field(
        description=(
            "A Turnstile site key is saved, so the forms can show the captcha. Together with "
            "``configured`` it says which of the two keys is missing."
        )
    )


class SettingSecurityCheck(BaseModel):
    """Whether a setting the deployment should have is set."""

    id: Literal["alert_webhook", "status_page"]
    status: SecurityCheckStatus
    setting: str = Field(description="The setting's key in Admin → Settings.")
    configured: bool


class AdminTokenSecurityCheck(BaseModel):
    """Actions recorded with the shared ``ADMIN_TOKEN``, which name no person."""

    id: Literal["admin_token_use"]
    status: SecurityCheckStatus
    token_set: bool = Field(description="The deployment's environment sets ``ADMIN_TOKEN``.")
    actions: int = Field(description="Audit log entries written with it since ``since``.")
    latest_at: datetime | None = Field(None, description="When the newest of them was recorded.")
    since: datetime


class WeakCredentialsSecurityCheck(BaseModel):
    """Credentials the control plane reports as shorter than the minimum length."""

    id: Literal["weak_credentials"]
    status: SecurityCheckStatus
    credentials: list[str] = Field(
        description="The environment variable names of the short ones, such as ``ADMIN_TOKEN``."
    )
    minimum_bytes: int


SecurityCheck = Annotated[
    SignupSecurityCheck
    | CaptchaSecurityCheck
    | SettingSecurityCheck
    | AdminTokenSecurityCheck
    | WeakCredentialsSecurityCheck,
    Field(discriminator="id"),
]


class AdminSecurityChecks(BaseModel):
    """The checklist, in the order the Overview lists it."""

    generated_at: datetime
    checks: list[SecurityCheck]


__all__ = [
    "AdminSecurityChecks",
    "AdminTokenSecurityCheck",
    "CaptchaSecurityCheck",
    "SecurityCheck",
    "SecurityCheckStatus",
    "SettingSecurityCheck",
    "SignupSecurityCheck",
    "WeakCredentialsSecurityCheck",
]
