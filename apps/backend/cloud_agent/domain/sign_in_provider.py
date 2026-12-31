"""Signing in through an identity provider: what an operator configures.

The browser goes to the provider with a PKCE challenge; the control plane exchanges the one-time
code for an RS256 identity token and checks it (``application.accounts.sign_in_provider``). It
proves only who the person is there; accounts and sessions stay this service's own (AGENTS.md § 5).
With any connection setting empty or unusable there is no button and the routes refuse.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent.domain.model_connections import ModelConnectionInvalid, clean_name
from cloud_agent.domain.model_sign_in import empty_or, plain_https
from cloud_agent.setting_definition import Setting, SettingGroup
from cloud_agent_shared.host_settings import Consequence

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The web app's page the provider sends the browser back to; the provider must allow exactly it.
CALLBACK_PATH = "/sign-in/provider"

KEY_NAME = "sign_in_provider.name"
KEY_AUTHORIZE_URL = "sign_in_provider.authorize_url"
KEY_TOKEN_URL = "sign_in_provider.token_url"
KEY_JWKS_URL = "sign_in_provider.jwks_url"
KEY_ISSUER = "sign_in_provider.issuer"
KEY_CLIENT_ID = "sign_in_provider.client_id"
KEY_CREATE = "sign_in_provider.create_accounts"
KEY_APPROVE = "sign_in_provider.approve_new_accounts"

MAX_ISSUER_CHARS = 512
MAX_CLIENT_ID_CHARS = 128
#: The longest subject a token may name; a longer one is refused, not cut.
MAX_SUBJECT_CHARS = 255
#: The longest email a token may name; a longer one is left out.
MAX_EMAIL_CHARS = 320


def _url(value: str) -> bool:
    """Empty, or a plain https:// URL."""
    return not value.strip() or plain_https(value.strip())


def _token(limit: int) -> Callable[[str], bool]:
    """A check for one word of printable ASCII: no space, no control character."""

    def check(value: str) -> bool:
        stripped = value.strip()
        return not stripped or (
            len(stripped) <= limit and all(33 <= ord(char) <= 126 for char in stripped)
        )

    return check


_URL_HINT = "An https:// address without a query or fragment."

SIGN_IN_PROVIDER_GROUP = SettingGroup(
    "Single sign-on",
    (
        Setting(
            KEY_NAME,
            "Provider name",
            default="",
            check=empty_or(clean_name),
            hint="1 to 64 characters.",
            description=(
                "The identity provider people can sign in with. Off until every setting above "
                "Allow sign-up with this provider is filled in."
            ),
            guide="local-accounts.md#signing-in-with-another-service",
        ),
        Setting(
            KEY_ISSUER,
            "Issuer",
            default="",
            check=_token(MAX_ISSUER_CHARS),
            consequence=Consequence(count="provider_links", when="changed"),
            hint="The exact iss the provider's tokens carry, without spaces.",
            description=(
                "Tokens must name this issuer. Changing it unlinks every account, and their owners "
                "must link again."
            ),
            guide="local-accounts.md#signing-in-with-another-service",
        ),
        Setting(
            KEY_CLIENT_ID,
            "Client ID",
            default="cloud-agent",
            check=_token(MAX_CLIENT_ID_CHARS),
            hint="Printable characters without spaces.",
            description=(
                "The client id this service presents, and the audience its tokens must name."
            ),
            guide="local-accounts.md#signing-in-with-another-service",
        ),
        Setting(
            KEY_AUTHORIZE_URL,
            "Authorization page",
            former_label="Authorization page URL",
            search_words="client_id redirect_uri code_challenge S256",
            default="",
            url=True,
            https_only=True,
            check=_url,
            hint=_URL_HINT,
            description=(
                "The provider's sign-in page. The provider must allow exactly <web address>"
                f"{CALLBACK_PATH} as the redirect."
            ),
            guide="local-accounts.md#signing-in-with-another-service",
        ),
        Setting(
            KEY_TOKEN_URL,
            "Token address",
            former_label="Token URL",
            search_words="PKCE client_id redirect_uri code_verifier access_token",
            default="",
            url=True,
            https_only=True,
            check=_url,
            hint=_URL_HINT,
            description=(
                "Where the control plane trades the provider's one-time code for an identity token. "
                "Called from the control plane only."
            ),
            guide="local-accounts.md#signing-in-with-another-service",
        ),
        Setting(
            KEY_JWKS_URL,
            "Keys address",
            former_label="Keys URL",
            search_words="RS256",
            default="",
            url=True,
            https_only=True,
            check=_url,
            hint=_URL_HINT,
            description="The provider's published keys (a JWKS) that identity tokens are checked with.",
            guide="local-accounts.md#signing-in-with-another-service",
        ),
        Setting(
            KEY_CREATE,
            "Allow sign-up with this provider",
            former_label="Create accounts",
            default=True,
            applies_to="New sign-ups",
            description=(
                "Needs Public sign-up. When off, people can sign in with it only after linking it to "
                "an account. Email sign-up is not affected."
            ),
            guide="local-accounts.md#signing-in-with-another-service",
        ),
        Setting(
            KEY_APPROVE,
            "Approve sign-ups from this provider automatically",
            former_label="Approve new accounts",
            default=False,
            applies_to="New sign-ups",
            description=(
                "Approves at once each account the provider's sign-in creates. Leave off unless the "
                "provider's own sign-up is gated as you want."
            ),
            guide="local-accounts.md#signing-in-with-another-service",
        ),
    ),
)


@dataclass(frozen=True)
class IdentityProvider:
    """A provider fully configured for sign-in, its values already checked."""

    name: str
    authorize_url: str
    token_url: str
    jwks_url: str
    issuer: str
    client_id: str

    def identity_key(self, subject: str) -> str:
        """The normalized value of a link to ``subject`` at this issuer."""
        return f"{self.issuer} {subject}"


def configured_provider(values: Mapping[str, str]) -> IdentityProvider | None:
    """The configured provider, or ``None`` while any setting is empty or unusable."""
    raw = {
        key: str(values.get(key) or "").strip()
        for key in (
            KEY_NAME,
            KEY_AUTHORIZE_URL,
            KEY_TOKEN_URL,
            KEY_JWKS_URL,
            KEY_ISSUER,
            KEY_CLIENT_ID,
        )
    }
    if not all(raw.values()):
        return None
    if not all(plain_https(raw[key]) for key in (KEY_AUTHORIZE_URL, KEY_TOKEN_URL, KEY_JWKS_URL)):
        return None
    issuer_ok = _token(MAX_ISSUER_CHARS)
    client_ok = _token(MAX_CLIENT_ID_CHARS)
    if not (issuer_ok(raw[KEY_ISSUER]) and client_ok(raw[KEY_CLIENT_ID])):
        return None
    try:
        name = clean_name(raw[KEY_NAME])
    except ModelConnectionInvalid:
        return None
    return IdentityProvider(
        name=name,
        authorize_url=raw[KEY_AUTHORIZE_URL],
        token_url=raw[KEY_TOKEN_URL],
        jwks_url=raw[KEY_JWKS_URL],
        issuer=raw[KEY_ISSUER],
        client_id=raw[KEY_CLIENT_ID],
    )
