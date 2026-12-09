"""One administrator setting's definition and the rules its values must meet.

Kept apart from the registry in :mod:`cloud_agent.settings`, which lists every
setting and owns the stored snapshot, and re-exported from it.
"""

from __future__ import annotations

import ipaddress
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import SplitResult, urlsplit

from pydantic import AnyHttpUrl, ValidationError

from cloud_agent_shared.sandbox_manager_compat import STORED_SETTING_KEYS

if TYPE_CHECKING:
    from collections.abc import Callable

SettingValue = str | int | float | bool
SettingKind = Literal["string", "boolean", "integer", "number"]
#: When a saved value reaches the code that uses it. ``unverified`` is the
#: default and makes no promise; every other mode names a checked reader.
ApplyMode = Literal["next_operation", "new_session", "restart", "host_reenroll", "unverified"]


class InvalidSetting(ValueError):
    """A value one setting refuses. ``key`` names the setting; nothing names the value."""

    def __init__(self, key: str, message: str) -> None:
        """Keep the refused setting's key beside a message that holds no supplied data."""
        super().__init__(message)
        self.key = key


class SettingTooShort(InvalidSetting):
    """A value shorter than its setting's minimum length; otherwise acceptable."""


class RefusedSettingKept(InvalidSetting):
    """A saved value its setting now refuses, kept because its default is elsewhere.

    Raised only for a setting with ``keep_refused_saved_value``: its reader
    refuses the kept value, so nothing is sent until it is replaced.
    """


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
    kind: SettingKind = "string"
    env: str | None = None
    description: str = "Applies to subsequent operations after settings synchronize."
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    secret: bool = False
    url: bool = False
    minimum_bytes: int = 0
    #: The floor arrived after deployments had already saved this value. A
    #: shorter saved or imported value still loads, and startup warns about
    #: it: refusing it would stop the control plane before the settings page
    #: that replaces it could open. Every new value is held to the floor.
    minimum_bytes_new_values_only: bool = False
    #: An empty environment value is imported as empty instead of meaning
    #: "unset". Only for a text setting whose empty value is itself a choice;
    #: its compose entry then defaults with ``${NAME-value}``, never ``:-``.
    empty_env_imports: bool = False
    #: A URL the code that uses it requires to be HTTPS, with no query.
    https_only: bool = False
    #: Also takes ``mailto:`` and one address: a support address is as likely
    #: as a support page. One plain address only: header fields would let the
    #: link prefill a message the user did not write.
    mailto: bool = False
    #: This setting's own rule for its text, after its length, choices and URL
    #: shape. It is given every such value, so it says whether empty is valid.
    check: Callable[[str], bool] | None = None
    #: What a valid value looks like, added to the message that refuses one.
    hint: str = ""
    #: When a saved value takes effect, checked against its readers.
    apply_mode: ApplyMode = "unverified"
    #: Which component must restart (``apply_mode="restart"``), or what else
    #: the administrator should know about when the value is used.
    apply_description: str = ""
    #: The reader this setting replaced used its default for a missing,
    #: unparsable or out-of-range environment value. The import keeps doing
    #: that rather than stopping the control plane on an old value.
    invalid_env_uses_default: bool = False
    #: A saved value this registry now refuses is kept, and reported, rather
    #: than replaced by the default. For a destination its reader sends
    #: credentials to, whose default is another destination: the default would
    #: send them somewhere the administrator never chose. The reader refuses
    #: the kept value instead, so nothing is sent until it is replaced.
    keep_refused_saved_value: bool = False
    #: For a secret: the settings that say where, and how, it is sent. While
    #: the secret is saved, an update that changes one of them must replace or
    #: clear it as well, so a write-only value never goes to a destination it
    #: was not entered for.
    sent_to: tuple[str, ...] = ()

    @property
    def storage_key(self) -> str:
        """Keep existing saved secrets readable across the service rename."""
        return STORED_SETTING_KEYS.get(self.key, self.key)

    def validate(self, value: Any, *, saved: bool = False) -> SettingValue:
        """Return a checked value, raising a message that contains no supplied data.

        ``saved`` marks a value already stored or imported from the
        environment rather than one an administrator is submitting now.
        """
        valid = True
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
                and len(value) <= (131072 if self.secret else 4096)
                and (not self.choices or value in self.choices)
                and (not self.url or not value or self._accepts_link(value, saved=saved))
                and (self.check is None or self.check(value))
            )
        if not valid:
            hint = f". {self.refusal_hint}" if self.refusal_hint else ""
            refusal = (
                RefusedSettingKept if saved and self.keep_refused_saved_value else InvalidSetting
            )
            raise refusal(self.key, f"Invalid value for {self.label} ({self.key}){hint}")
        # Last, and its own error: a stored key saved before its minimum
        # existed is still the key everything was signed or encrypted with.
        if (
            isinstance(value, str)
            and value
            and len(value.encode()) < self.minimum_bytes
            and not (saved and self.minimum_bytes_new_values_only)
        ):
            raise SettingTooShort(
                self.key,
                f"Invalid value for {self.label} ({self.key}): "
                f"use at least {self.minimum_bytes} bytes",
            )
        return value

    @property
    def refusal_hint(self) -> str:
        """What a valid value looks like, for the message that refuses one.

        The setting's ``hint`` when it has one; otherwise, for a link, the link
        rule as ``https_only`` and ``mailto`` shape it. A link with a ``check``
        of its own takes less than that rule, so it gives its own ``hint``.
        """
        if self.hint or not self.url or self.check is not None:
            return self.hint
        if self.https_only:
            return "Use an https:// address without a query or fragment."
        web = "Use an http:// or https:// address without a fragment"
        return f"{web}, or mailto: and one address." if self.mailto else f"{web}."

    def _accepts_link(self, value: str, *, saved: bool) -> bool:
        """Whether a value that is set is a link this setting may hold."""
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
        if self.minimum is not None:
            result["minimum"] = self.minimum
        if self.maximum is not None:
            result["maximum"] = self.maximum
        if self.choices:
            result["choices"] = list(self.choices)
        if self.minimum_bytes:
            result["minimum_bytes"] = self.minimum_bytes
        result["apply_mode"] = self.apply_mode
        if self.apply_description:
            result["apply_description"] = self.apply_description
        if self.sent_to:
            result["sent_to"] = list(self.sent_to)
        return result


def _web_url(value: str) -> SplitResult | None:
    """``value`` parsed, if it is an absolute HTTP(S) URL a browser can use as written."""
    if any(char.isspace() or ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
        return None
    try:
        # The browser uses a WHATWG URL parser for saved appearance links.
        # urlsplit alone accepts malformed hosts (such as percent signs or
        # spaces) that would break the root layout.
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

    Agent packages are verified against the registry's integrity hash, but the
    hash comes from the same registry, so a registry reached over the public
    internet must be reached over TLS.
    """
    if not value:
        return True
    parsed = _web_url(value)
    if parsed is None or parsed.query:
        return False
    return parsed.scheme == "https" or _private_host(parsed.hostname or "")


def _private_host(host: str) -> bool:
    """Whether plain HTTP to ``host`` stays on this machine or a private network.

    Loopback addresses and ``localhost`` names, and a single-label name such as
    a Compose service (``verdaccio``), which public DNS cannot answer.
    """
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return bool(host) and "." not in host


# The code that uses these three refuses anything else, so the editor asks it
# rather than keeping a second copy of the rule.
def _github_install_url(value: str) -> bool:
    from cloud_agent.source_control.source_control import github_install_url_is_usable

    return not value or github_install_url_is_usable(value)


def _gitlab_redirect_uri(value: str) -> bool:
    from cloud_agent.source_control.source_control import gitlab_redirect_uri_is_usable

    return not value or gitlab_redirect_uri_is_usable(value)


def _github_api_url(value: str) -> bool:
    # Never empty: the App has no request to make without an API to send it to.
    from cloud_agent.source_control.source_control import github_api_url_is_usable

    return github_api_url_is_usable(value)


def _numeric(
    key: str,
    label: str,
    category: str,
    default: int | float,
    minimum: float,
    maximum: float,
    *,
    env: str | None = None,
    description: str = "Applies to subsequent operations after settings synchronize.",
    apply_mode: ApplyMode = "unverified",
    apply_description: str = "",
    invalid_env_uses_default: bool = False,
) -> Setting:
    return Setting(
        key,
        label,
        category,
        default,
        kind="integer" if isinstance(default, int) else "number",
        env=env,
        minimum=minimum,
        maximum=maximum,
        description=description,
        apply_mode=apply_mode,
        apply_description=apply_description,
        invalid_env_uses_default=invalid_env_uses_default,
    )


#: RFC 7518 §3.2's floor for an HS256 key, which the session key has always
#: been held to. Below it a signing key is brute-forceable offline from any one
#: value it signed, and every sandbox holds a worker token the control signing
#: key signed; a bearer secret that short is guessable outright.
MINIMUM_CREDENTIAL_BYTES = 32
