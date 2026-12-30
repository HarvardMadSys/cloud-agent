"""Signing in at a model provider for a key: what an operator configures.

The browser goes to the provider's authorization page, and the control plane exchanges the one-time
code, with a PKCE verifier, for the owner's own key, saved as one of their model connections
(``application.models.model_sign_in``). It signs no one in here and decides no admission
(AGENTS.md § 5).
With a needed setting empty or unusable there is no offer and the routes refuse.

With an account creation URL the provider instead makes the owner's account in one click, answering
the application secret and a random handle that stands for the owner
(``docs/agents/specs/2026-12-07-model-provider-accounts.md``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from cloud_agent.domain.model_connections import (
    ModelConnectionInvalid,
    clean_base_url,
    clean_models,
    clean_name,
)
from cloud_agent.setting_definition import MINIMUM_CREDENTIAL_BYTES, Setting, SettingGroup

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

#: The web app's page the provider sends the browser back to; the operator registers it.
CALLBACK_PATH = "/settings/models/connected"

KEY_NAME = "model_sign_in.name"
KEY_AUTHORIZE_URL = "model_sign_in.authorize_url"
KEY_KEY_URL = "model_sign_in.key_url"
KEY_BASE_URL = "model_sign_in.base_url"
KEY_MODELS = "model_sign_in.models"
KEY_SECRET = "model_sign_in.secret"
KEY_ACCOUNT_URL = "model_sign_in.account_url"


def split_models(value: str) -> list[str]:
    """The model ids a saved value lists."""
    return [item for item in value.replace(",", " ").split() if item]


def empty_or(cleaner: Callable[[str], object]) -> Callable[[str], bool]:
    """A setting check: empty, or a value ``cleaner`` takes."""

    def check(value: str) -> bool:
        if not value.strip():
            return True
        try:
            cleaner(value)
        except ModelConnectionInvalid:
            return False
        return True

    return check


def _header_value(value: str) -> bool:
    """Empty, or what an HTTP header carries unchanged: printable ASCII without spaces."""
    return all(33 <= ord(char) <= 126 for char in value)


def _no_fragment(value: str) -> bool:
    return "#" not in value


MODEL_SIGN_IN_GROUP = SettingGroup(
    "Sign in with a model provider",
    (
        Setting(
            KEY_NAME,
            "Provider name",
            default="",
            description=(
                "The model provider owners can sign in to for a key of their own. Off until this "
                "section is filled in."
            ),
            guide="operations.md#signing-in-at-a-provider-for-a-key",
            check=empty_or(clean_name),
            hint="1 to 64 characters.",
        ),
        Setting(
            KEY_AUTHORIZE_URL,
            "Authorization page",
            former_label="Authorization page URL",
            search_words="code_challenge S256",
            default="",
            url=True,
            https_only=True,
            check=_no_fragment,
            hint="An https:// address without a query or fragment.",
            description=(
                "The provider's page where owners sign in and approve a key. Register <web address>"
                f"{CALLBACK_PATH} as its callback."
            ),
            guide="operations.md#signing-in-at-a-provider-for-a-key",
        ),
        Setting(
            KEY_KEY_URL,
            "Key exchange address",
            former_label="Key exchange URL",
            search_words="PKCE code_verifier",
            default="",
            url=True,
            https_only=True,
            check=_no_fragment,
            hint="An https:// address without a query or fragment.",
            description=(
                "Where the control plane trades the provider's one-time code for the owner's key. "
                "Never called from a browser or a sandbox."
            ),
            guide="operations.md#signing-in-at-a-provider-for-a-key",
        ),
        Setting(
            KEY_ACCOUNT_URL,
            "Account creation address",
            former_label="Account creation URL",
            default="",
            url=True,
            https_only=True,
            check=_no_fragment,
            hint="An https:// address on the Base URL's origin, without a query or fragment.",
            description=(
                "Optional. Owners get an account and key in one click instead of signing in at the "
                "provider. Needs the Application secret."
            ),
            guide="operations.md#one-click-where-the-provider-makes-the-account",
        ),
        Setting(
            KEY_BASE_URL,
            "Base URL",
            former_label="Inference Base URL",
            default="",
            applies_to="New connections",
            description=(
                "The Base URL the new connection uses. Owners who already have a connection to it "
                "are not offered sign-in."
            ),
            guide="operations.md#signing-in-at-a-provider-for-a-key",
            check=empty_or(clean_base_url),
            hint="An https:// address on port 443, without a query.",
        ),
        Setting(
            KEY_MODELS,
            "Models",
            default="",
            comma_separated=True,
            applies_to="New connections",
            description=(
                "Model ids the new connection lists, comma-separated. Each is checked with the new key."
            ),
            guide="operations.md#signing-in-at-a-provider-for-a-key",
            check=empty_or(lambda value: clean_models(split_models(value))),
            hint="1 to 16 model ids.",
        ),
        Setting(
            KEY_SECRET,
            "Application secret",
            search_words="X-Application-Secret",
            default="",
            secret=True,
            minimum_bytes=MINIMUM_CREDENTIAL_BYTES,
            check=_header_value,
            hint="Printable characters without spaces.",
            sent_to=(KEY_BASE_URL,),
            description=(
                "Optional. A secret the provider issued for models it serves to this deployment "
                "only. Sent to the Base URL's host and nowhere else."
            ),
            guide="operations.md#models-the-provider-keeps-for-this-deployment",
        ),
    ),
)


@dataclass(frozen=True)
class SignInProvider:
    """A provider fully configured for sign-in, its values already checked.

    With ``account_url`` the provider makes the owner's account in one click, and ``authorize_url``
    and ``key_url`` are empty.
    """

    name: str
    authorize_url: str
    key_url: str
    base_url: str
    models: tuple[str, ...]
    account_url: str = ""

    @property
    def creates_account(self) -> bool:
        """Whether the provider makes the account in one click."""
        return bool(self.account_url)


@dataclass(frozen=True)
class ModelAccountClaim:
    """One setup's hold on an owner's account setup at a provider that makes accounts.

    ``handle`` stands for the owner at the provider. A claim is given back by its ``until``, so a
    setup that outlived its own claim leaves the next setup's in place.
    """

    handle: str
    until: datetime
    #: The provider account the handle stands for, where the provider also signs people in.
    identity_key: str | None = None
    #: The connection the owner's last setup saved.
    connection_id: str | None = None


def plain_https(url: str) -> bool:
    """Whether ``url`` is an https:// URL with a host and neither query nor fragment."""
    parts = urlsplit(url)
    return (
        parts.scheme == "https" and bool(parts.hostname) and not parts.query and not parts.fragment
    )


def https_origin(url: str) -> tuple[str, int] | None:
    """The host and port of an HTTPS URL with no credentials in it; ``None`` otherwise."""
    try:
        parts = urlsplit(url)
        port = parts.port or 443
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return None
    return parts.hostname.lower(), port


def configured_provider(values: Mapping[str, str]) -> SignInProvider | None:
    """The configured provider, or ``None`` while a needed setting is empty or unusable.

    An account creation URL must be on the Base URL's origin and needs the application secret;
    without one, the authorization page and key exchange URLs are needed.
    """
    raw = {
        setting.key: str(values.get(setting.key) or "").strip()
        for setting in MODEL_SIGN_IN_GROUP.settings
    }
    if not all(raw[key] for key in (KEY_NAME, KEY_BASE_URL, KEY_MODELS)):
        return None
    try:
        name = clean_name(raw[KEY_NAME])
        base_url = clean_base_url(raw[KEY_BASE_URL])
        models = tuple(clean_models(split_models(raw[KEY_MODELS])))
    except ModelConnectionInvalid:
        return None
    account_url = raw[KEY_ACCOUNT_URL]
    if account_url:
        if not raw[KEY_SECRET] or not plain_https(account_url):
            return None
        if https_origin(account_url) is None or https_origin(account_url) != https_origin(base_url):
            return None
        return SignInProvider(
            name=name,
            authorize_url="",
            key_url="",
            base_url=base_url,
            models=models,
            account_url=account_url,
        )
    for key in (KEY_AUTHORIZE_URL, KEY_KEY_URL):
        if not raw[key] or not plain_https(raw[key]):
            return None
    return SignInProvider(
        name=name,
        authorize_url=raw[KEY_AUTHORIZE_URL],
        key_url=raw[KEY_KEY_URL],
        base_url=base_url,
        models=models,
    )
