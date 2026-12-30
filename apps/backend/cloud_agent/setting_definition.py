"""What declares an administrator setting, its rules, and its place on the Settings pages.

The settings themselves are in ``cloud_agent.settings_pages``, one module for each page.
"""

from __future__ import annotations

import math
import re
from dataclasses import KW_ONLY, dataclass, field
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import SplitResult, urlsplit

from pydantic import AnyHttpUrl, ValidationError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent_shared.host_settings import AppliesTo, Consequence, HostSetting

SettingValue = str | int | float | bool
SettingKind = Literal["string", "boolean", "integer", "number"]
#: The unit a number is stored in. The admin pages write 86400 seconds as "1 day".
SettingUnit = Literal[
    "seconds",
    "hours",
    "days",
    "bytes",
    "KiB",
    "MiB",
    "millicores",
    "per 15 minutes",
    "per hour",
    "per day",
    "port",
]


class InvalidSetting(ValueError):
    """A value one setting refuses, named by ``key``.

    The message says nothing of the value, but for what a setting's own ``saved_as`` names, which
    no secret has.
    """

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key


class SettingTooShort(InvalidSetting):
    """A value shorter than its setting's minimum length, otherwise acceptable."""


class RefusedSettingKept(InvalidSetting):
    """A saved value refused now but kept, as its setting's ``keep_refused_saved_value`` asks."""


class SettingsRevisionConflict(Exception):
    """Settings were saved after the revision an update was reviewed against."""


#: NUL and half of a surrogate pair, which PostgreSQL does not take in a text.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")
_CONTACT_MAILTO = re.compile(
    r"mailto:[A-Za-z0-9.!#$%&'*+/=^_`{|}~-]+"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Setting:
    """One value administrators can change, with its rules and the words the admin pages show."""

    key: str
    label: str
    _: KW_ONLY
    #: The name the admin pages showed before, which their search still finds.
    former_label: str = ""
    #: The settings that are stored, given a revision and saved together with this one.
    document: Literal[
        "application", "servers", "server", "sandbox-archive", "compute", "autoscaling", "lease"
    ] = "application"
    #: What else the search of the admin pages finds it by: words of its guide that its
    #: description leaves out.
    search_words: str = ""
    default: SettingValue
    #: The document whose setting of the same key is the default instead, as it is at the time.
    default_from: Literal["compute"] | None = None
    #: What no value means, in words, where it is no value the service knows. ``default`` then only
    #: says the kind.
    unset: str = ""
    #: What empty means, in words, where the default is something else.
    empty: str = ""
    minimum: float | None = None
    maximum: float | None = None
    #: The environment variable a first start imports the value from.
    env: str | None = None
    #: What the administrator needs to know beyond the label, in one short sentence.
    description: str = ""
    #: The section that explains the setting, as ``page.md#section`` under ``docs/developer``.
    guide: str = ""
    #: The texts it takes, each with the name the admin pages show for it.
    choices: Mapping[str, str] = field(default_factory=dict)
    #: The unit of an amount; a plain count has none.
    unit: SettingUnit | None = None
    #: What 0 means where it is not an amount, such as "No limit".
    zero: str = ""
    #: What a change applies to, where it does not apply at once.
    applies_to: AppliesTo | None = None
    #: What follows from a change, said before it is saved.
    consequence: Consequence | None = None
    #: What cloud servers cost, or how many there are, follows from it. A list of what somebody else
    #: changed never folds it away.
    costs: bool = False
    #: The same of each choice, where more than one has something to say.
    on_choice: Mapping[str, str] = field(default_factory=dict)
    #: What a text names, where it is not free: the page offers what there is.
    refers_to: Literal["server", "ssh-key", "account", "server-setup"] | None = None
    #: A text of entries separated by commas.
    comma_separated: bool = False
    #: Of such a text: the first entry is tried first.
    ordered: bool = False
    #: What each of the entries is: the page then says at once which one is not.
    entries: Literal["domain"] | None = None
    #: What an empty text means where the administrator should be warned of it.
    when_empty: str = ""
    #: Where its changes are recorded that its history has no record of, in a sentence.
    recorded_elsewhere: str = ""
    #: A text of several lines.
    multiline: bool = False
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
    #: The setting's own rule where one value can be written in several ways: the text to save, or a
    #: ``ValueError`` that says what to change.
    saved_as: Callable[[str], str] | None = None
    #: Keep a saved value this registry now refuses instead of using the default: for where or how
    #: credentials or account mail are sent, and for who needs no approval, the default is a way
    #: the administrator never chose. Its reader takes nothing from what is refused.
    keep_refused_saved_value: bool = False
    #: For a secret: the settings that say where it is sent. An update that changes one must replace
    #: or clear the secret as well, so it never goes where it was not entered for.
    sent_to: tuple[str, ...] = ()
    #: For a secret: the environment variable with the path of a file that the deployment mounts. The
    #: secret in it is used while none is saved, where the deployment itself has it sent.
    mounted_env: str | None = None
    #: Whether the text of that file is such a secret, as its reader loads it.
    mounted_check: Callable[[str], bool] | None = None

    @property
    def full_name(self) -> str:
        """The name with the key, for messages read away from the page: labels repeat."""
        # The document that the default is from has the same key.
        whose = " of auto-scaling" if self.default_from else ""
        return f"{self.label}{whose} ({self.key})"

    @property
    def kind(self) -> SettingKind:
        """The kind of value the setting holds: its default's."""
        if isinstance(self.default, bool):
            return "boolean"
        if isinstance(self.default, int):
            return "integer"
        return "number" if isinstance(self.default, float) else "string"

    def validate(self, value: Any, *, saved: bool = False) -> SettingValue:
        """Return a checked value as it is saved, or raise :class:`InvalidSetting`.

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
                and not _UNSTORABLE.search(value)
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
            elif self.kind == "string" and isinstance(value, str) and _UNSTORABLE.search(value):
                hint = ": it has a character that cannot be saved; enter it again"
            raise self._refused(hint, saved=saved)
        # Its own error: a saved key shorter than its minimum is still the key everything was signed
        # or encrypted with.
        if isinstance(value, str) and value and len(value.encode()) < self.minimum_bytes:
            raise SettingTooShort(
                self.key,
                f"Invalid value for {self.full_name}: use at least {self.minimum_bytes} bytes",
            )
        if self.saved_as is None:
            return value
        try:
            return self.saved_as(str(value))
        except ValueError as exc:
            raise self._refused(f". {exc}", saved=saved) from None

    def _refused(self, hint: str, *, saved: bool) -> InvalidSetting:
        kept = saved and self.keep_refused_saved_value
        refusal = RefusedSettingKept if kept else InvalidSetting
        return refusal(self.key, f"Invalid value for {self.full_name}{hint}")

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
        parsed = web_url(value)
        return parsed is not None and (
            not self.https_only or (parsed.scheme == "https" and not parsed.query)
        )

    def definition(self) -> dict[str, Any]:
        """The public editor definition, without environment or credential values."""
        result: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "description": self.description,
            "kind": self.kind,
            "default": self.default,
            "secret": self.secret,
        }
        if self.former_label:
            result["former_label"] = self.former_label
        if self.guide:
            result["guide"] = self.guide
        if self.unit:
            result["unit"] = self.unit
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


type When = tuple[Mapping[str, SettingValue], ...]
"""Alternatives, each naming settings of the group's own document and the values it needs."""


@dataclass(frozen=True)
class SettingGroup:
    """Settings shown together under one title, in the order shown.

    ``advanced`` and ``when`` hold for the whole group. Settings under one title that differ in
    them are groups of the same title, one after the other.
    """

    title: str
    settings: tuple[Setting | HostSetting, ...]
    #: Tuning most deployments leave alone, shown folded.
    advanced: bool = False
    #: Shown only while one of these holds; always without any.
    when: When = ()


@dataclass(frozen=True)
class Ordered:
    """A rule between two settings: the first may not exceed the second."""

    smaller: str
    larger: str


@dataclass(frozen=True)
class SettingsPage:
    """One page of Admin → Settings."""

    #: Its address: ``/admin/settings/<key>``.
    key: str
    title: str
    section: Literal["Service", "Work", "Infrastructure", "Administration"]
    groups: tuple[SettingGroup, ...]
    ordered: tuple[Ordered, ...] = ()


def web_url(value: str) -> SplitResult | None:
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


#: RFC 7518 §3.2's floor for an HS256 key. Below it a signing key is brute-forceable offline from
#: any one value it signed, and every sandbox holds a worker token the control signing key signed.
MINIMUM_CREDENTIAL_BYTES = 32
