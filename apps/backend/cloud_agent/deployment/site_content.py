"""A deployment's own public content: its Terms of Service and the people behind it.

Optional files the deployment's repository reviews and mounts read-only at

:data:`SITE_CONTENT_DIR`: ``site.yaml`` (``source_url`` and ``members``) and

``terms.<locale>.txt``, which replace the Admin Terms settings, and

``confirmations.yaml``, the statements sign-up asks to confirm beside the Terms. An unreadable or invalid

file is logged and treated as absent, so a mistake hides a page rather than stopping

sign-in.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from cloud_agent.logging_utils import get_logger

#: Where the control-plane Compose service mounts the deployment's directory.
SITE_CONTENT_DIR = Path("/etc/cloud-agent/site")
#: The UI's languages, in fallback order.
LOCALES = ("en", "zh-CN")
#: The Admin settings that deployment Terms files replace.
TERMS_SETTINGS = ("accounts.terms_url", "accounts.terms_text")
#: The API path of an inline photo (``api/site_config.py``), completed by its digest.
PHOTO_PATH = "/v1/agent/site-config/photos/"

_MAX_FILE_BYTES = 256 * 1024
_MAX_MEMBERS = 50
_MAX_ROLES = 10
_MAX_LABEL = 200
#: A statement is a sentence or two, where a label is a few words.
_MAX_STATEMENT = 1000
_MAX_CONFIRMATIONS = 10
_CONFIRMATION_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_SITE_KEYS = {"source_url", "members"}
_MEMBER_KEYS = {"name", "website", "photo_url", "badge", "roles"}

logger = get_logger(__name__)


class SiteContentError(ValueError):
    """A site content file that cannot be used as written."""


@dataclass(frozen=True)
class InlinePhoto:
    """A photo ``site.yaml`` carries itself, published at an address made from its content."""

    media_type: str
    data: bytes
    #: Over the type and the bytes, so an address never serves anything else.
    digest: str


@dataclass(frozen=True)
class TeamMember:
    """One person on the Team page. Labels map a locale to its text."""

    name: str
    website: str = ""
    #: An HTTPS URL, the photo itself, or empty.
    photo: str | InlinePhoto = ""
    badge: dict[str, str] = field(default_factory=dict)
    roles: tuple[dict[str, str], ...] = ()

    def public(self) -> dict[str, object]:
        """The member as the site configuration publishes it.

        Every page reads this, so an inline photo is named by its path below the API's base
        address and never carried.
        """
        result: dict[str, object] = {
            "name": self.name,
            "website": self.website,
            "badge": dict(self.badge),
            "roles": [dict(role) for role in self.roles],
        }
        if isinstance(self.photo, InlinePhoto):
            result["photoUrl"] = PHOTO_PATH + self.photo.digest
        elif self.photo:
            result["photoUrl"] = self.photo
        return result


@dataclass(frozen=True)
class Confirmation:
    """One statement a new account confirms on its own. ``label`` maps a locale to its text."""

    id: str
    label: dict[str, str]


@dataclass(frozen=True)
class SiteContent:
    """What the deployment's files say; empty where a file is absent."""

    terms: dict[str, str] = field(default_factory=dict)
    source_url: str = ""
    team: tuple[TeamMember, ...] = ()
    confirmations: tuple[Confirmation, ...] = ()

    def inline_photo(self, digest: str) -> InlinePhoto | None:
        """The inline photo of a member with this digest, or ``None``."""
        for member in self.team:
            if isinstance(member.photo, InlinePhoto) and member.photo.digest == digest:
                return member.photo
        return None


def _check_encodable(value: str, where: str) -> None:
    """An escape in YAML can name half a character, which no response can carry."""
    try:
        value.encode()
    except UnicodeEncodeError:
        raise SiteContentError(f"{where} has a character that UTF-8 cannot encode") from None


def _http_url(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise SiteContentError(f"{where} must be a string")
    _check_encodable(value, where)
    url = value.strip()
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise SiteContentError(f"{where} is not a URL: {exc}") from None
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.username:
        raise SiteContentError(f"{where} must be an absolute http(s) URL")
    return url


def _text(value: object, where: str, limit: int = _MAX_LABEL) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SiteContentError(f"{where} must be non-empty text")
    _check_encodable(value, where)
    if len(value) > limit:
        raise SiteContentError(f"{where} is longer than {limit} characters")
    return value.strip()


def _photo(value: object, where: str) -> str | InlinePhoto:
    """Public portraits use HTTPS or an inline raster, never executable image formats."""
    if isinstance(value, str) and value.startswith(
        ("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")
    ):
        header, encoded = value.split(",", 1)
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise SiteContentError(f"{where} must contain valid base64 image data") from None
        if not data:
            raise SiteContentError(f"{where} must contain non-empty image data")
        return InlinePhoto(
            media_type=header.removeprefix("data:").removesuffix(";base64"),
            data=data,
            digest=hashlib.sha256(value.encode()).hexdigest(),
        )
    url = _http_url(value, where)
    if urlsplit(url).scheme != "https":
        raise SiteContentError(f"{where} must be an absolute https URL")
    return url


def _localized(value: object, where: str, limit: int = _MAX_LABEL) -> dict[str, str]:
    """Text for every locale, or a mapping of locale to text."""
    if isinstance(value, str):
        text = _text(value, where, limit)
        return dict.fromkeys(LOCALES, text)
    if not isinstance(value, Mapping) or not value:
        raise SiteContentError(f"{where} must be text or a mapping of locale to text")
    unknown = set(value) - set(LOCALES)
    if unknown:
        raise SiteContentError(
            f"{where} names unknown locales: {', '.join(sorted(map(str, unknown)))}"
        )
    return {
        locale: _text(value[locale], f"{where}.{locale}", limit)
        for locale in LOCALES
        if locale in value
    }


def _member(value: object, index: int) -> TeamMember:
    where = f"members[{index}]"
    if not isinstance(value, Mapping):
        raise SiteContentError(f"{where} must be a mapping")
    unknown = set(value) - _MEMBER_KEYS
    if unknown:
        raise SiteContentError(f"{where} has unknown keys: {', '.join(sorted(map(str, unknown)))}")
    roles = value.get("roles", [])
    if not isinstance(roles, list) or len(roles) > _MAX_ROLES:
        raise SiteContentError(f"{where}.roles must be a list of at most {_MAX_ROLES}")
    return TeamMember(
        name=_text(value.get("name"), f"{where}.name"),
        website=_http_url(value["website"], f"{where}.website") if "website" in value else "",
        photo=_photo(value["photo_url"], f"{where}.photo_url") if "photo_url" in value else "",
        badge=_localized(value["badge"], f"{where}.badge") if "badge" in value else {},
        roles=tuple(_localized(role, f"{where}.roles[{i}]") for i, role in enumerate(roles)),
    )


def _yaml(raw: str, name: str) -> object:
    try:
        return yaml.safe_load(raw)
    except Exception as exc:
        # Not only a YAMLError: a date that does not exist raises what `datetime` raises.
        raise SiteContentError(f"{name} is not valid YAML: {exc}") from None


def parse_site_yaml(raw: str) -> tuple[str, tuple[TeamMember, ...]]:
    """The source link and members ``site.yaml`` declares, or :class:`SiteContentError`."""
    document = _yaml(raw, "site.yaml")
    if document is None:
        return "", ()
    if not isinstance(document, Mapping):
        raise SiteContentError("site.yaml must be a mapping")
    unknown = set(document) - _SITE_KEYS
    if unknown:
        raise SiteContentError(
            f"site.yaml has unknown keys: {', '.join(sorted(map(str, unknown)))}"
        )
    source = document.get("source_url")
    source_url = _http_url(source, "source_url") if source else ""
    members = document.get("members") or []
    if not isinstance(members, list) or len(members) > _MAX_MEMBERS:
        raise SiteContentError(f"members must be a list of at most {_MAX_MEMBERS}")
    return source_url, tuple(_member(member, index) for index, member in enumerate(members))


def parse_confirmations(raw: str) -> tuple[Confirmation, ...]:
    """What ``confirmations.yaml`` asks for, in order, or :class:`SiteContentError`."""
    document = _yaml(raw, "confirmations.yaml")
    if document is None:
        return ()
    if not isinstance(document, list) or len(document) > _MAX_CONFIRMATIONS:
        raise SiteContentError(
            f"confirmations.yaml must be a list of at most {_MAX_CONFIRMATIONS} statements"
        )
    found: dict[str, Confirmation] = {}
    for index, item in enumerate(document):
        where = f"confirmations[{index}]"
        if not isinstance(item, Mapping) or set(item) != {"id", "label"}:
            raise SiteContentError(f"{where} must have an id and a label, and nothing else")
        name = item["id"]
        if not isinstance(name, str) or not _CONFIRMATION_ID.fullmatch(name):
            raise SiteContentError(f"{where}.id must be a short lowercase name")
        if name in found:
            raise SiteContentError(f"{where}.id repeats {name}")
        found[name] = Confirmation(
            name, _localized(item["label"], f"{where}.label", _MAX_STATEMENT)
        )
    return tuple(found.values())


def _read(path: Path) -> str | None:
    """A file's text, or ``None`` when it does not exist."""
    try:
        with path.open("rb") as handle:
            data = handle.read(_MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise SiteContentError(f"{path.name} cannot be read: {exc.strerror}") from None
    if len(data) > _MAX_FILE_BYTES:
        raise SiteContentError(f"{path.name} is larger than {_MAX_FILE_BYTES} bytes")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise SiteContentError(f"{path.name} is not UTF-8") from None


def read_site_content(directory: Path) -> SiteContent:
    """Read every file, logging and skipping one that cannot be used."""
    terms: dict[str, str] = {}
    for locale in LOCALES:
        try:
            text = (_read(directory / f"terms.{locale}.txt") or "").strip()
        except SiteContentError as exc:
            logger.warning("site_content_ignored %s", exc)
            continue
        if text:
            terms[locale] = text
    source_url: str = ""
    team: tuple[TeamMember, ...] = ()
    try:
        raw = _read(directory / "site.yaml")
        if raw is not None:
            source_url, team = parse_site_yaml(raw)
    except SiteContentError as exc:
        logger.warning("site_content_ignored %s", exc)
    confirmations: tuple[Confirmation, ...] = ()
    try:
        confirmations = parse_confirmations(_read(directory / "confirmations.yaml") or "")
    except SiteContentError as exc:
        logger.warning("site_content_ignored %s", exc)
    return SiteContent(terms=terms, source_url=source_url, team=team, confirmations=confirmations)


_lock = threading.Lock()
_cached: tuple[tuple[object, ...], SiteContent] | None = None


def _fingerprint(directory: Path) -> tuple[object, ...]:
    marks: list[object] = [str(directory)]
    for name in ("site.yaml", "confirmations.yaml", *(f"terms.{locale}.txt" for locale in LOCALES)):
        try:
            stat = os.stat(directory / name)
        except OSError:
            marks.append(None)
        else:
            marks.append((stat.st_mtime_ns, stat.st_size, stat.st_ino))
    return tuple(marks)


def site_content() -> SiteContent:
    """The deployment's content, read again only when a file changed."""
    global _cached
    mark = _fingerprint(SITE_CONTENT_DIR)
    with _lock:
        if _cached is not None and _cached[0] == mark:
            return _cached[1]
    content = read_site_content(SITE_CONTENT_DIR)
    with _lock:
        _cached = (mark, content)
    return content


def terms_text_for(terms: Mapping[str, str]) -> str:
    """The Terms the settings editor shows in place of the Admin text: English, else the first."""
    return terms.get("en") or next(iter(terms.values()), "")
