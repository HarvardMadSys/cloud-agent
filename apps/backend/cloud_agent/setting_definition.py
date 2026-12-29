"""One administrator setting's definition and the rules its values must meet."""

from __future__ import annotations

import ipaddress
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import SplitResult, urlsplit

from pydantic import AnyHttpUrl, ValidationError

if TYPE_CHECKING:
    from collections.abc import Callable

SettingValue = str | int | float | bool
SettingKind = Literal["string", "boolean", "integer", "number"]


class InvalidSetting(ValueError):
    """A value one setting refuses, named by ``key``; nothing names the value."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key


class SettingTooShort(InvalidSetting):
    """A value shorter than its setting's minimum length, otherwise acceptable."""


class RefusedSettingKept(InvalidSetting):
    """A saved value refused now but kept, as its setting's ``keep_refused_saved_value`` asks."""


class SettingsRevisionConflict(Exception):
    """Settings were saved after the revision an update was reviewed against."""


_CONTACT_MAILTO = re.compile(
    r"mailto:[A-Za-z0-9.!#$%&'*+/=^_`{|}~-]+"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Setting:
    """An admin-editable value and its public validation rules."""

    key: str
    label: str
    category: str
    default: SettingValue
    minimum: float | None = None
    maximum: float | None = None
    env: str | None = None
    #: What the administrator needs to know beyond the label, in one short sentence.
    description: str = ""
    #: The section that explains the setting, as ``page.md#section`` under ``docs/developer``.
    guide: str = ""
    choices: tuple[str, ...] = ()
    secret: bool = False
    url: bool = False
    minimum_bytes: int = 0
    #: The most characters of a text; ``None`` is the usual limit, larger for a secret.
    maximum_length: int | None = None
    #: A URL the code that uses it requires to be HTTPS, with no query.
    https_only: bool = False
    #: Also takes ``mailto:`` and one address, without header fields, which could prefill a message.
    mailto: bool = False
    #: The setting's own rule for its text; it says whether empty is valid.
    check: Callable[[str], bool] | None = None
    #: What a valid value looks like, added to the message that refuses one.
    hint: str = ""
    #: Keep a saved value this registry now refuses instead of using the default: for where or how
    #: credentials or account mail are sent, the default is a way the administrator never chose.
    #: Its reader refuses the kept value, so nothing is sent until it is replaced.
    keep_refused_saved_value: bool = False
    #: For a secret: the settings that say where it is sent. An update that changes one must replace
    #: or clear the secret as well, so it never goes where it was not entered for.
    sent_to: tuple[str, ...] = ()

    @property
    def kind(self) -> SettingKind:
        """The kind of value the setting holds: its default's."""
        if isinstance(self.default, bool):
            return "boolean"
        if isinstance(self.default, int):
            return "integer"
        return "number" if isinstance(self.default, float) else "string"

    def validate(self, value: Any, *, saved: bool = False) -> SettingValue:
        """Return a checked value, raising a message that contains no supplied data.

        ``saved`` marks a value already stored or imported from the environment.
        """
        valid = True
        if saved and self.choices and isinstance(value, str):
            value = self._saved_choice(value)
        if self.kind == "boolean":
            valid = isinstance(value, bool)
        elif self.kind in {"number", "integer"}:
            try:
                valid = (
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and math.isfinite(value)
                    and (self.kind != "integer" or isinstance(value, int))
                )
            except OverflowError:
                valid = False
            if valid:
                valid = (self.minimum is None or value >= self.minimum) and (
                    self.maximum is None or value <= self.maximum
                )
        else:
            valid = (
                isinstance(value, str)
                and "\x00" not in value
                and len(value) <= self.length_limit
                and (not self.choices or value in self.choices)
                and (not self.url or not value or self._accepts_link(value, saved=saved))
                and (self.check is None or self.check(value))
            )
        if not valid:
            hint = f". {self.refusal_hint}" if self.refusal_hint else ""
            # Before any other reason: the text must be shortened first.
            if self.kind == "string" and isinstance(value, str) and len(value) > self.length_limit:
                hint = f": use at most {self.length_limit:,} characters"
            refusal = (
                RefusedSettingKept if saved and self.keep_refused_saved_value else InvalidSetting
            )
            raise refusal(self.key, f"Invalid value for {self.label} ({self.key}){hint}")
        # Its own error: a saved key shorter than its minimum is still the key everything was signed
        # or encrypted with.
        if isinstance(value, str) and value and len(value.encode()) < self.minimum_bytes:
            raise SettingTooShort(
                self.key,
                f"Invalid value for {self.label} ({self.key}): "
                f"use at least {self.minimum_bytes} bytes",
            )
        return value

    def _saved_choice(self, value: str) -> str:
        """The choice a saved text stands for, or the text itself.

        A setting may have taken any text before its choices were listed, and readers of such a
        text ignored case or surrounding space and took an empty one as the default. A new value
        must be a choice as it is written.
        """
        if value in self.choices:
            return value
        meant = (value.strip() or str(self.default)).lower()
        return next((choice for choice in self.choices if choice.lower() == meant), value)

    @property
    def length_limit(self) -> int:
        """The most characters the setting's text may have."""
        if self.maximum_length is not None:
            return self.maximum_length
        return 131072 if self.secret else 4096

    @property
    def refusal_hint(self) -> str:
        """What a valid value looks like, for the message that refuses one."""
        if self.hint or not self.url or self.check is not None:
            return self.hint
        if self.https_only:
            return "Use an https:// address without a query or fragment."
        web = "Use an http:// or https:// address without a fragment"
        return f"{web}, or mailto: and one address." if self.mailto else f"{web}."

    def _accepts_link(self, value: str, *, saved: bool) -> bool:
        if self.mailto and value[:7].lower() == "mailto:":
            return bool(_CONTACT_MAILTO.fullmatch(value))
        parsed = _web_url(value)
        return parsed is not None and (
            not self.https_only or (parsed.scheme == "https" and not parsed.query)
        )

    def definition(self) -> dict[str, Any]:
        """The public editor definition, without environment or credential values."""
        result: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "category": self.category,
            "description": self.description,
            "kind": self.kind,
            "default": self.default,
            "secret": self.secret,
        }
        if self.guide:
            result["guide"] = self.guide
        if self.minimum is not None:
            result["minimum"] = self.minimum
        if self.maximum is not None:
            result["maximum"] = self.maximum
        if self.choices:
            result["choices"] = list(self.choices)
        if self.kind == "string":
            result["maximum_length"] = self.length_limit
        if self.minimum_bytes:
            result["minimum_bytes"] = self.minimum_bytes
        if self.sent_to:
            result["sent_to"] = list(self.sent_to)
        return result


def _web_url(value: str) -> SplitResult | None:
    """``value`` parsed, if it is an absolute HTTP(S) URL a browser can use as written."""
    if any(char.isspace() or ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
        return None
    try:
        # The browser parses saved links as WHATWG URLs; urlsplit alone accepts malformed hosts that
        # would break the root layout.
        AnyHttpUrl(value)
        parsed = urlsplit(value)
        _ = parsed.port
    except (ValueError, ValidationError):
        return None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        return None
    return parsed


def _package_registry_url(value: str) -> bool:
    """Empty, or an HTTPS registry; plain HTTP only to this machine or a private name.

    A package's integrity hash comes from the same registry.
    """
    if not value:
        return True
    parsed = _web_url(value)
    if parsed is None or parsed.query:
        return False
    return parsed.scheme == "https" or _private_host(parsed.hostname or "")


def _private_host(host: str) -> bool:
    """Whether plain HTTP to ``host`` stays on this machine or a private network.

    That is loopback, or a single-label name such as a Compose service, which public DNS cannot
    answer.
    """
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return bool(host) and "." not in host


def _github_install_url(value: str) -> bool:
    from cloud_agent.source_control.source_control import github_install_url_is_usable

    return not value or github_install_url_is_usable(value)


def _gitlab_redirect_uri(value: str) -> bool:
    from cloud_agent.source_control.source_control import gitlab_redirect_uri_is_usable

    return not value or gitlab_redirect_uri_is_usable(value)


def _github_api_url(value: str) -> bool:
    # Never empty: the App needs an API to send requests to.
    from cloud_agent.source_control.source_control import github_api_url_is_usable

    return github_api_url_is_usable(value)


#: RFC 7518 §3.2's floor for an HS256 key. Below it a signing key is brute-forceable offline from
#: any one value it signed, and every sandbox holds a worker token the control signing key signed.
MINIMUM_CREDENTIAL_BYTES = 32
