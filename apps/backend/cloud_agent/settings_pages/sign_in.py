"""Settings → Sign-in: who gets an account, and how people sign in."""

from __future__ import annotations

import re

from cloud_agent.domain.sign_in_provider import SIGN_IN_PROVIDER_GROUP
from cloud_agent.domain.signup_domains import SIGNUP_DOMAINS, checked_domains
from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage
from cloud_agent_shared.host_settings import Consequence

_PROVIDER_SIGNUPS = (
    "In place of the email and phone limits. "
    "Lower it if anyone can get an account at the provider: the default assumes not."
)
_TERMS_TEXT_LENGTH = 50_000
_DOMAINS_LENGTH = 50_000
_ONE_LIMIT = "One limit for all sign-ups whose client address is not known."
_DIGITS = re.compile(r"(?:[1-9][0-9]{0,2})?")
_PREFIXES = re.compile(r"(?:\s*\+[1-9][0-9]{0,6}\s*)(?:,\s*\+[1-9][0-9]{0,6}\s*)*|")


def _emails(value: str) -> bool:
    return all("@" in item and " " not in item.strip() for item in value.split(",") if item.strip())


PAGE = SettingsPage(
    key="sign-in",
    title="Sign-in",
    section="Service",
    groups=(
        SettingGroup(
            "Sign-up",
            (
                Setting(
                    "accounts.signup_enabled",
                    "Public sign-up",
                    default=True,
                    applies_to="New sign-ups",
                    consequence=Consequence("Anyone who knows the address can apply.", to=True),
                    env="AGENT_LOCAL_SIGNUP_ENABLED",
                    description=(
                        "Lets anyone create an account with an email or a phone number. Signing up "
                        "never grants Agent use by itself."
                    ),
                ),
                Setting(
                    "accounts.approval_policy",
                    "Approval",
                    former_label="Agent approval",
                    default="manual",
                    choices={
                        "manual": "An administrator approves",
                        "domains": "Listed domains need none",
                    },
                    applies_to="New sign-ups",
                    consequence=Consequence(
                        "People at the listed domains get access at once.", to="domains"
                    ),
                    env="AGENT_LOCAL_SIGNUP_APPROVAL",
                    description=(
                        "manual: an administrator approves each account. domains: verified "
                        "accounts at a listed domain are approved at once."
                    ),
                    guide="local-accounts.md#identity-and-admission",
                ),
            ),
        ),
        SettingGroup(
            "Sign-up",
            (
                Setting(
                    SIGNUP_DOMAINS,
                    "Domains that need no approval",
                    former_label="Signup domain allowlist",
                    default="",
                    comma_separated=True,
                    entries="domain",
                    when_empty="The list is empty, so everyone who signs up gets access at once.",
                    recorded_elsewhere=(
                        "A domain added or removed on the former page Sign-up rules has a record of "
                        "its own in the audit log."
                    ),
                    saved_as=checked_domains,
                    maximum_length=_DOMAINS_LENGTH,
                    # Without its entries the list would be empty, which approves every account.
                    keep_refused_saved_value=True,
                    applies_to="New sign-ups",
                    description=(
                        "An address at one of these domains needs no approval once the link sent to "
                        "it is followed. *.example.edu lists only the subdomains."
                    ),
                    guide="local-accounts.md#identity-and-admission",
                ),
            ),
            when=({"accounts.approval_policy": "domains"},),
        ),
        SettingGroup(
            "Sign-up",
            (
                Setting(
                    "accounts.require_email_verification",
                    "Verify email addresses",
                    former_label="Require email verification",
                    search_words="SMTP",
                    default=True,
                    applies_to="New sign-ups",
                    env="AGENT_LOCAL_SIGNUP_REQUIRE_EMAIL_VERIFICATION",
                    description=(
                        "When off, sign-up works without mail, but a new email address is not "
                        "proven until a link sent to it is followed."
                    ),
                    guide="local-accounts.md#identity-and-admission",
                ),
                Setting(
                    "accounts.signup_admin_notify",
                    "Email administrators about applications",
                    former_label="Email administrators about new applications",
                    default=True,
                    env="AGENT_LOCAL_SIGNUP_ADMIN_NOTIFY",
                    description=(
                        "Sent when an application starts waiting for approval, if mail is "
                        "configured."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Sign-up",
            (
                Setting(
                    "accounts.signup_notify_emails",
                    "Send applications to",
                    former_label="New application recipients",
                    default="",
                    comma_separated=True,
                    check=_emails,
                    hint="Use comma-separated email addresses.",
                    env="AGENT_LOCAL_SIGNUP_NOTIFY_EMAILS",
                    description=(
                        "Comma-separated. Empty sends to every local administrator with a verified "
                        "email."
                    ),
                ),
            ),
            when=({"accounts.signup_admin_notify": True},),
        ),
        SettingGroup(
            "Terms of Service",
            (
                Setting(
                    "accounts.terms_url",
                    "Terms address",
                    former_label="Terms of Service URL",
                    default="",
                    url=True,
                    env="AGENT_LOCAL_TERMS_URL",
                    description=(
                        "Linked from the sign-up consent. Agreeing is required to sign up either "
                        "way."
                    ),
                ),
                Setting(
                    "accounts.terms_text",
                    "Terms text",
                    former_label="Terms of Service text",
                    default="",
                    multiline=True,
                    maximum_length=_TERMS_TEXT_LENGTH,
                    env="AGENT_LOCAL_TERMS_TEXT",
                    description=(
                        "Shown on /terms and at sign-up when no Terms address is set. Plain text, "
                        f"at most {_TERMS_TEXT_LENGTH:,} characters; blank lines separate paragraphs."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Administrators",
            (
                Setting(
                    "accounts.admin_emails",
                    "Always administrators",
                    former_label="Administrator email addresses",
                    default="",
                    comma_separated=True,
                    check=_emails,
                    hint="Use comma-separated email addresses.",
                    env="AGENT_LOCAL_ADMIN_EMAILS",
                    description=(
                        "Comma-separated. An account whose proven email is listed becomes an "
                        "administrator when it signs in."
                    ),
                    guide="local-accounts.md#the-first-administrator",
                ),
            ),
        ),
        SettingGroup(
            "Staying signed in",
            (
                Setting(
                    "accounts.session_ttl_days",
                    "Sign in again after",
                    former_label="Session lifetime (days)",
                    default=30,
                    minimum=1,
                    maximum=365,
                    unit="days",
                    applies_to="New sign-ins",
                    env="AGENT_LOCAL_SESSION_TTL_DAYS",
                    description="How long a sign-in lasts. It is never extended by use.",
                ),
                Setting(
                    "session_cookie_secure",
                    "HTTPS only",
                    former_label="Require HTTPS session cookies",
                    default=True,
                    consequence=Consequence("Sign-in cookies are sent over plain HTTP.", to=False),
                    env="AGENT_SESSION_COOKIE_SECURE",
                    description=(
                        "Keep enabled for HTTPS deployments. Disable only for local HTTP "
                        "development."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Phone sign-in",
            (
                Setting(
                    "accounts.sms_enabled",
                    "Phone sign-in",
                    search_words="SMS text message Tencent SMS",
                    default=False,
                    env="AGENT_LOCAL_SMS_ENABLED",
                    description=(
                        "Sign-up, sign-in and binding with a code sent by text message. Needs a "
                        "configured provider."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Phone sign-in",
            (
                Setting(
                    "accounts.sms_default_country_code",
                    "Default country code",
                    default="",
                    check=lambda value: bool(_DIGITS.fullmatch(value)),
                    hint="Use 1-3 digits without +, such as 86.",
                    env="AGENT_LOCAL_SMS_DEFAULT_COUNTRY_CODE",
                    description="Prepended to a number entered without +.",
                ),
                Setting(
                    "accounts.sms_allowed_prefixes",
                    "Allowed country codes",
                    former_label="Allowed number prefixes",
                    default="",
                    comma_separated=True,
                    check=lambda value: bool(_PREFIXES.fullmatch(value)),
                    hint="Use comma-separated prefixes such as +86,+1.",
                    env="AGENT_LOCAL_SMS_ALLOWED_PREFIXES",
                    description="Comma-separated. Empty allows every number the provider accepts.",
                ),
            ),
            when=({"accounts.sms_enabled": True},),
        ),
        SIGN_IN_PROVIDER_GROUP,
        SettingGroup(
            "Captcha",
            (
                Setting(
                    "accounts.turnstile_site_key",
                    "Turnstile site key",
                    default="",
                    env="AGENT_TURNSTILE_SITE_KEY",
                    description="Public; shown to the sign-up and phone-code forms.",
                ),
                Setting(
                    "accounts.turnstile_secret_key",
                    "Turnstile secret key",
                    default="",
                    secret=True,
                    env="AGENT_TURNSTILE_SECRET_KEY",
                    description="When empty, captcha is not checked.",
                ),
            ),
        ),
        SettingGroup(
            "Attempt limits",
            (
                Setting(
                    "accounts.login_per_15min",
                    "Sign-ins per account and address",
                    former_label="Sign-in attempts per account per address (15 min)",
                    default=5,
                    minimum=1,
                    maximum=1000,
                    unit="per 15 minutes",
                    env="AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_15MIN",
                    description="Also the window of a browser recognized by its device cookie.",
                ),
                Setting(
                    "accounts.login_account_per_15min",
                    "Sign-ins per account",
                    former_label="Sign-in attempts per account from every address (15 min)",
                    default=50,
                    minimum=1,
                    maximum=10_000,
                    unit="per 15 minutes",
                    env="AGENT_LOCAL_LOGIN_ACCOUNT_RATE_LIMIT_PER_15MIN",
                    description=(
                        "Browsers recognized by their device cookie share a window of this size."
                    ),
                ),
                Setting(
                    "accounts.login_ip_per_hour",
                    "Sign-ins per address",
                    former_label="Sign-in attempts per address (hour)",
                    default=20,
                    minimum=1,
                    maximum=10_000,
                    unit="per hour",
                    env="AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_HOUR_PER_IP",
                ),
                Setting(
                    "accounts.signup_per_hour",
                    "Sign-ups per address",
                    former_label="Sign-ups per address (hour)",
                    default=5,
                    minimum=1,
                    maximum=1000,
                    unit="per hour",
                    env="AGENT_LOCAL_SIGNUP_RATE_LIMIT_PER_HOUR",
                ),
                Setting(
                    "accounts.signup_per_day",
                    "Sign-ups per address, daily",
                    former_label="Sign-ups per address (day)",
                    default=10,
                    minimum=1,
                    maximum=10_000,
                    unit="per day",
                    env="AGENT_LOCAL_SIGNUP_RATE_LIMIT_PER_DAY",
                ),
                Setting(
                    "accounts.provider_signup_per_hour",
                    "Provider sign-ups per address",
                    former_label="Sign-ups through the sign-in provider per address (hour)",
                    default=50,
                    minimum=1,
                    maximum=10_000,
                    unit="per hour",
                    description=_PROVIDER_SIGNUPS,
                    guide="local-accounts.md#signing-in-with-another-service",
                ),
                Setting(
                    "accounts.provider_signup_per_day",
                    "Provider sign-ups per address, daily",
                    former_label="Sign-ups through the sign-in provider per address (day)",
                    default=100,
                    minimum=1,
                    maximum=10_000,
                    unit="per day",
                    description=_PROVIDER_SIGNUPS,
                    guide="local-accounts.md#signing-in-with-another-service",
                ),
                Setting(
                    "accounts.signup_require_resolved_ip",
                    "Refuse sign-up without a client address",
                    default=False,
                    env="AGENT_LOCAL_SIGNUP_REQUIRE_RESOLVED_CLIENT_IP",
                    description=(
                        "Refuse a sign-up whose client address is unknown, instead of counting it "
                        "in the budget such sign-ups share."
                    ),
                    guide="configuration.md#accounts",
                ),
                Setting(
                    "accounts.unresolved_signup_per_hour",
                    "Sign-ups without an address",
                    former_label="Sign-ups without a client address (hour, all together)",
                    default=5,
                    minimum=1,
                    maximum=1000,
                    unit="per hour",
                    env="AGENT_LOCAL_UNRESOLVED_SIGNUP_RATE_LIMIT_PER_HOUR",
                    description=_ONE_LIMIT,
                ),
                Setting(
                    "accounts.unresolved_signup_per_day",
                    "Sign-ups without an address, daily",
                    former_label="Sign-ups without a client address (day, all together)",
                    default=10,
                    minimum=1,
                    maximum=10_000,
                    unit="per day",
                    env="AGENT_LOCAL_UNRESOLVED_SIGNUP_RATE_LIMIT_PER_DAY",
                    description=_ONE_LIMIT,
                ),
            ),
            advanced=True,
        ),
        SettingGroup(
            "Phone code limits",
            (
                Setting(
                    "accounts.sms_code_ttl_s",
                    "Code lifetime",
                    former_label="Code lifetime (seconds)",
                    default=300,
                    minimum=60,
                    maximum=600,
                    unit="seconds",
                ),
                Setting(
                    "accounts.sms_send_cooldown_s",
                    "Wait between codes",
                    former_label="Seconds between codes to one number",
                    default=60,
                    minimum=60,
                    maximum=3600,
                    unit="seconds",
                    description="Between two codes to the same number.",
                ),
                Setting(
                    "accounts.sms_max_attempts",
                    "Tries per code",
                    former_label="Checks per code",
                    default=5,
                    minimum=1,
                    maximum=10,
                ),
                Setting(
                    "accounts.sms_send_per_phone_hour",
                    "Codes per number",
                    former_label="Codes per number per hour",
                    default=5,
                    minimum=1,
                    maximum=100,
                    unit="per hour",
                ),
                Setting(
                    "accounts.sms_send_per_phone_day",
                    "Codes per number, daily",
                    former_label="Codes per number per day",
                    default=10,
                    minimum=1,
                    maximum=1000,
                    unit="per day",
                ),
                Setting(
                    "accounts.sms_send_per_ip_hour",
                    "Codes per address",
                    former_label="Codes per address per hour",
                    default=20,
                    minimum=1,
                    maximum=1000,
                    unit="per hour",
                ),
                Setting(
                    "accounts.sms_send_per_ip_day",
                    "Codes per address, daily",
                    former_label="Codes per address per day",
                    default=100,
                    minimum=1,
                    maximum=10_000,
                    unit="per day",
                ),
                Setting(
                    "accounts.sms_verify_per_phone_15min",
                    "Tries per number",
                    former_label="Checks per number per 15 minutes",
                    default=10,
                    minimum=1,
                    maximum=1000,
                    unit="per 15 minutes",
                ),
                Setting(
                    "accounts.sms_verify_per_ip_hour",
                    "Tries per address",
                    former_label="Checks per address per hour",
                    default=30,
                    minimum=1,
                    maximum=10_000,
                    unit="per hour",
                ),
            ),
            advanced=True,
            when=({"accounts.sms_enabled": True},),
        ),
    ),
)
