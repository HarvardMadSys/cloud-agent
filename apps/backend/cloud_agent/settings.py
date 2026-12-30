"""Validated, database-backed application settings shared by both listeners.

``cloud_agent.settings_pages`` declares them; this module stores, checks and reads their values.

The environment is imported once, when the settings row is first created, and the service keys it
lacks are generated then (:data:`GENERATED_ON_FIRST_START`). After that the database is
authoritative. Secrets are encrypted under a separate domain and never returned to the browser.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import os
import secrets
import threading
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.crypto.credential_cipher import CredentialCipher, CredentialCipherError
from cloud_agent.crypto.domain_cipher import settings_root_key
from cloud_agent.domain.execution_profiles import ExecutionProfile
from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.logging_utils import apply_logging_settings, get_logger
from cloud_agent.setting_definition import (
    MINIMUM_CREDENTIAL_BYTES as MINIMUM_CREDENTIAL_BYTES,
    InvalidSetting as InvalidSetting,
    RefusedSettingKept,
    Setting,
    SettingsRevisionConflict as SettingsRevisionConflict,
    SettingTooShort,
    SettingValue,
)
from cloud_agent.settings_pages import SETTINGS_PAGES
from cloud_agent.settings_pages.tab_categories import TAB_CATEGORIES

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence


class _StoredSettings(Protocol):
    """What this module asks of ``Storage.settings``."""

    async def read_settings(self, *, after_revision: int = -1) -> tuple[int, dict[str, Any]]: ...

    async def seed_settings(self, values: Mapping[str, Any]) -> tuple[int, dict[str, Any]]: ...


class SettingsEncryptionError(Exception):
    """Persisted settings cannot be encrypted or decrypted safely."""


#: The operator's alert webhook, which the settings API checks before saving it.
ALERT_WEBHOOK_SETTING = "alert_webhook_url"

SETTINGS: tuple[Setting, ...] = tuple(
    setting
    for page in SETTINGS_PAGES
    for group in page.groups
    for setting in group.settings
    if isinstance(setting, Setting) and setting.document == "application"
)
#: The variable of ``default_execution_profile``.
ENV_DEFAULT_EXECUTION_PROFILE = "AGENT_DEFAULT_EXECUTION_PROFILE"
#: What stored credentials are encrypted with: once saved, neither replaced nor cleared.
KEPT_KEYS = ("source_control_encryption_key", "compute_encryption_key")
#: Pairs of settings whose first may not exceed the second.
_ORDERED = tuple(pair for page in SETTINGS_PAGES for pair in page.ordered)
SETTINGS_BY_KEY = {setting.key: setting for setting in SETTINGS}
_SETTINGS_BY_ENV = {setting.env: setting for setting in SETTINGS if setting.env}

_lock = threading.RLock()
_values: dict[str, SettingValue] | None = None
_revision = -1


def _cipher(key: str) -> CredentialCipher:
    secret = settings_root_key()
    if len(secret.encode()) < 32:
        raise SettingsEncryptionError(
            "A settings encryption key of at least 32 bytes is required to store secret settings"
        )
    return CredentialCipher(secret, domain=b"cloud-agent/admin-settings/v1/" + key.encode())


def _encode(setting: Setting, value: SettingValue) -> Any:
    if setting.secret and value:
        return {"ciphertext": _cipher(setting.key).encrypt(str(value))}
    return value


def _opened(setting: Setting, stored: Any) -> str:
    """A stored secret as its text; an error names the setting, never the value."""
    if not isinstance(stored, dict) or set(stored) != {"ciphertext"}:
        raise ValueError(f"Unencrypted stored secret for {setting.full_name}")
    cipher = _cipher(setting.key)
    try:
        return cipher.decrypt(stored["ciphertext"])
    except CredentialCipherError:
        raise SettingsEncryptionError(
            f"Stored secret for {setting.full_name} could not be decrypted"
        ) from None


def _decode(
    encoded: Mapping[str, Any],
    problems: dict[str, str],
    *,
    changed: Collection[str] = (),
    refused: dict[str, ValueError] | None = None,
    broken: dict[str, str] | None = None,
) -> dict[str, SettingValue]:
    """Decrypt and check a stored snapshot, collecting what it cannot apply in ``problems``.

    A value this registry no longer accepts falls back to its default, and a stored pair out of
    order to both defaults, rather than refusing every setting at once. Two are kept: a key short of
    a newer minimum length, whose default is no key at all, and one marked
    ``keep_refused_saved_value``, whose default is another destination or transport. ``changed``
    keys stay strict: what refuses one goes into ``refused``. A secret that does not decrypt, or is
    stored unencrypted, raises; with ``broken`` it goes there and reads as unset.
    """
    values: dict[str, SettingValue] = {}
    refused = {} if refused is None else refused
    for setting in SETTINGS:
        value = encoded.get(setting.key)
        if value is None:
            value = setting.default
        if setting.secret and value:
            try:
                value = _opened(setting, value)
            except (SettingsEncryptionError, ValueError) as exc:
                if broken is None:
                    raise
                broken[setting.key] = str(exc)
                value = setting.default
        try:
            values[setting.key] = setting.validate(value, saved=True)
        except ValueError as exc:
            if setting.key in changed:
                refused[setting.key] = exc
                values[setting.key] = setting.default
            elif isinstance(exc, SettingTooShort):
                problems[setting.key] = f"{exc}; the saved value stays in use until it is replaced"
                values[setting.key] = value
            elif isinstance(exc, RefusedSettingKept):
                problems[setting.key] = (
                    f"{exc}; the saved value is kept, and is not used until it is replaced"
                )
                values[setting.key] = value
            else:
                problems[setting.key] = f"{exc}; using the default instead"
                values[setting.key] = setting.default
    _settle_pairs(values, problems, changed, refused)
    return values


def _settle_pairs(
    values: dict[str, SettingValue],
    problems: dict[str, str],
    changed: Collection[str],
    refused: dict[str, ValueError],
) -> None:
    """Refuse both halves of a crossed pair of which one is changed; use the defaults for others."""
    own = set(refused)
    for smaller, larger, message in _crossed_pairs(values):
        if smaller in own or larger in own:
            continue
        if smaller in changed or larger in changed:
            # A changed one first: the older route names the first alone.
            for key in sorted((smaller, larger), key=lambda half: half not in changed):
                refused.setdefault(key, ValueError(message))
            continue
        # Every default pair is ordered. The two upload pairs share a key, whose default is also
        # its maximum: using it leaves the pair before still ordered.
        for key in (smaller, larger):
            problems[key] = f"{message}; using the defaults for both instead"
        values[smaller] = SETTINGS_BY_KEY[smaller].default
        values[larger] = SETTINGS_BY_KEY[larger].default


def _crossed_pairs(values: Mapping[str, Any]) -> Iterator[tuple[str, str, str]]:
    """The keys of each pair whose first exceeds its second, and the message that says so."""
    for pair in _ORDERED:
        if values[pair.smaller] > values[pair.larger]:
            smaller, larger = SETTINGS_BY_KEY[pair.smaller], SETTINGS_BY_KEY[pair.larger]
            yield pair.smaller, pair.larger, f"{smaller.full_name} cannot exceed {larger.full_name}"


def _validate_relations(values: Mapping[str, Any]) -> None:
    for _smaller, _larger, message in _crossed_pairs(values):
        raise ValueError(message)


def encode_change(key: str, value: Any) -> Any:
    """One checked value as it is stored, a secret encrypted; ``None``, the default, stays ``None``."""
    setting = SETTINGS_BY_KEY.get(key)
    if setting is None:
        raise ValueError("Unknown setting")
    return None if value is None else _encode(setting, setting.validate(value))


def encode_changes(changes: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a patch and encrypt its secrets; ``None`` returns a setting to its default."""
    if not changes or len(changes) > len(SETTINGS):
        raise ValueError("Supply one or more known settings")
    return {key: encode_change(key, value) for key, value in changes.items()}


def validate_settings_update(
    previous: Mapping[str, Any],
    encoded: Mapping[str, Any],
    refused: dict[str, ValueError] | None = None,
) -> dict[str, Any]:
    """Validate an atomic update against the snapshot it replaces; return the values to store.

    Only the changed keys are held to this registry, so a value an earlier release saved cannot
    block the update that repairs it. A secret that no longer decrypts is refused until it is
    entered again or cleared: no process takes over settings that hold one. Stored credential
    encryption keys stay stable, and one that no longer decrypts raises, as does a new secret. A secret that was entered
    again unchanged stays as it is stored, since two encryptions of one text differ.

    Everything that refuses the update goes into ``refused``, by setting. A setting that is in it
    already is not checked against the others. Without it the first refusal is raised.
    """
    found: dict[str, ValueError] = {} if refused is None else refused
    changed = {key for key in SETTINGS_BY_KEY if previous.get(key) != encoded.get(key)}
    broken: dict[str, str] = {}
    left: dict[str, str] = {}
    before = _decode(previous, {}, broken=broken)
    after = _decode(encoded, {}, changed=changed, refused=found, broken=left)
    for key, problem in left.items():
        if key in KEPT_KEYS or key in changed:
            raise SettingsEncryptionError(problem)
        found.setdefault(key, InvalidSetting(key, f"{problem}. Enter it again, or clear it."))
    for key in KEPT_KEYS:
        if key not in found and (before[key] or key in broken) and before[key] != after[key]:
            found[key] = ValueError(
                f"{SETTINGS_BY_KEY[key].full_name} cannot be replaced or reset without "
                "re-encrypting stored credentials"
            )
    for setting in SETTINGS:
        if setting.key in found:
            continue
        moved = _moved_secret(setting, before, after, changed) or _moved_file(
            setting, before, after, broken
        )
        if moved:
            found[setting.key] = moved
    if refused is None and found:
        raise next(iter(found.values()))
    kept = {
        setting.key: previous[setting.key]
        for setting in SETTINGS
        if setting.secret
        and previous.get(setting.key)
        and encoded.get(setting.key)
        and before[setting.key] == after[setting.key]
    }
    return {**encoded, **kept}


def _moved_secret(
    setting: Setting,
    before: Mapping[str, SettingValue],
    after: Mapping[str, SettingValue],
    changed: Collection[str],
) -> InvalidSetting | None:
    """The refusal to send a saved secret where it was not entered for, if the update would.

    An administrator who can change where a write-only secret goes must not have it sent somewhere
    new without knowing it: a change to a setting in its ``sent_to`` needs the secret entered again,
    or cleared, in the same update.
    """
    if not before[setting.key] or setting.key in changed:
        return None
    moved = [SETTINGS_BY_KEY[key] for key in setting.sent_to if before[key] != after[key]]
    if not moved:
        return None
    again = "again" if _mounted_elsewhere(setting, after) else "again, or clear it,"
    return InvalidSetting(
        setting.key,
        f"Enter {setting.full_name} {again} to change {_named(moved)}: a saved secret is sent only "
        "where it was entered for.",
    )


def _moved_file(
    setting: Setting,
    before: Mapping[str, SettingValue],
    after: Mapping[str, SettingValue],
    broken: Collection[str],
) -> InvalidSetting | None:
    """The same for a secret that the deployment mounts as a file, used while none is saved.

    It belongs to the address that the deployment gives. Where it was in use at another one already
    it stays so, until that address is changed.
    """
    if after[setting.key]:
        return None
    was_in_use = not before[setting.key] and setting.key not in broken
    places = _mounted_elsewhere(setting, after)
    moved = [place for place in places if before[place.key] != after[place.key]]
    if not (moved if was_in_use else places):
        return None
    needed = f"again to change {_named(moved)}" if moved else f"to keep {_named(places)}"
    return InvalidSetting(
        setting.key,
        f"Enter {setting.full_name} {needed}: the deployment's own secret is sent only where the "
        "deployment says.",
    )


def _mounted_elsewhere(setting: Setting, values: Mapping[str, SettingValue]) -> list[Setting]:
    """Where a mounted secret would be sent and the deployment does not send it."""
    if not _mounted_file(setting):
        return []
    places = [SETTINGS_BY_KEY[key] for key in setting.sent_to]
    return [place for place in places if values[place.key] != _deployment_value(place)]


def _mounted_file(setting: Setting) -> str | None:
    """The file that holds the secret while none is saved. The Compose file mounts a device for none."""
    path = os.environ.get(setting.mounted_env, "") if setting.mounted_env else ""
    return path if os.path.isfile(path) else None


def has_mounted_secret(setting: Setting) -> bool:
    """Whether the deployment mounts a secret that can be used, as it is while none is saved."""
    path = _mounted_file(setting)
    if path is None:
        return False
    try:
        found = os.stat(path)
        version = (found.st_ino, found.st_ctime_ns, found.st_size)
        return _holds_secret(setting.key, path, version)
    except (OSError, UnicodeDecodeError):
        return False


@functools.lru_cache(maxsize=4)
def _holds_secret(key: str, path: str, _version: tuple[int, ...]) -> bool:
    """Checked once for each version of the file, since that takes up to a third of a second."""
    check = SETTINGS_BY_KEY[key].mounted_check
    with open(path, encoding="utf-8") as file:
        return check is not None and check(file.read())


def named_ssh_address() -> str:
    """The address that the deployment names for its own server, used while none is saved."""
    return os.environ.get("AGENT_CONTROL_PLANE_SSH_HOST", "").strip()


def _deployment_value(setting: Setting) -> SettingValue:
    """What the deployment gives a setting: the value in its environment, else the default."""
    raw = os.environ.get(setting.env, "") if setting.env else ""
    with contextlib.suppress(ValueError, OverflowError):
        return _parse_env_value(setting, raw) if raw else setting.default
    return setting.default


def _named(places: Sequence[Setting]) -> str:
    names = [place.full_name for place in places]
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _parse_env_value(setting: Setting, raw: str) -> Any:
    """Convert one non-empty environment value, raising on an invalid one."""
    value: Any
    if setting.kind == "integer":
        value = int(raw)
    elif setting.kind == "number":
        value = float(raw)
    elif setting.kind == "boolean":
        if raw.lower() not in {"true", "false", "yes", "no", "1", "0"}:
            raise ValueError("invalid boolean")
        value = raw.lower() in {"true", "yes", "1"}
    else:
        value = raw.strip() if not setting.secret else raw
    if setting.key == "log_level":
        value = raw.strip().upper()
        value = {"WARN": "WARNING", "FATAL": "CRITICAL"}.get(value, value)
    elif setting.key == "log_format":
        normalized = raw.strip().lower()
        value = normalized if normalized in {"text", "json"} else "text"
    return setting.validate(value, saved=True)


def initial_settings() -> dict[str, Any]:
    """Import the registered environment variables, refusing an invalid value."""
    result: dict[str, Any] = {}
    values: dict[str, SettingValue] = {setting.key: setting.default for setting in SETTINGS}
    for setting in SETTINGS:
        value: Any = setting.default
        raw = os.environ.get(setting.env, "") if setting.env else ""
        if raw:
            try:
                value = _parse_env_value(setting, raw)
            except SettingTooShort:
                raise ValueError(
                    f"Invalid initial configuration for {setting.label} "
                    f"({setting.env}): use at least {setting.minimum_bytes} bytes"
                ) from None
            except (ValueError, OverflowError):
                raise ValueError(
                    f"Invalid initial configuration for {setting.label} ({setting.env})"
                ) from None
        values[setting.key] = value
        result[setting.key] = _encode(setting, value)
    _validate_relations(values)
    return result


def apply_settings(revision: int, encoded: Mapping[str, Any]) -> None:
    """Atomically adopt a committed snapshot, ignoring stale reads.

    A stored value this registry refuses is reported once per adopted revision, by key only.
    """
    global _values, _revision
    problems: dict[str, str] = {}
    adopted = False
    with _lock:
        if _values is not None and revision <= _revision:
            return
        values = _decode(encoded, problems)
        if revision >= _revision:
            adopted = revision != _revision
            logging_changed = _values is None or any(
                values[key] != _values[key] for key in ("log_level", "log_format")
            )
            _values, _revision = values, revision
            if logging_changed:
                apply_logging_settings(str(values["log_level"]), str(values["log_format"]))
    if adopted and problems:
        logger = get_logger(__name__)
        for problem in dict.fromkeys(problems.values()):
            logger.warning("saved setting not applied as stored: %s", problem)


def saved_values(encoded: Mapping[str, Any]) -> tuple[dict[str, SettingValue], dict[str, str]]:
    """The values in use for a stored snapshot, and what is wrong with a stored one, by setting."""
    problems: dict[str, str] = {}
    values = _decode(encoded, problems, broken=problems)
    return values, problems


def settings_response(revision: int, encoded: Mapping[str, Any]) -> dict[str, Any]:
    """Build the editor response with write-only secret status."""
    values = _decode(encoded, {})
    locked = {key for key in KEPT_KEYS if values[key]}
    return {
        "revision": revision,
        "definitions": [
            {
                **setting.definition(),
                # COMPAT(remove-after=2027-01-31): it goes with ``tab_categories``.
                "category": TAB_CATEGORIES[setting.key],
                "read_only": setting.key in locked,
            }
            for setting in SETTINGS
        ],
        "values": {
            setting.key: None if setting.secret else values[setting.key] for setting in SETTINGS
        },
        "secret_configured": {
            setting.key: bool(values[setting.key]) for setting in SETTINGS if setting.secret
        },
        "setup": setup_status(values),
    }


def setup_status(values: Mapping[str, SettingValue]) -> dict[str, Any]:
    """Report incomplete features using field names and status, never saved values."""
    groups: list[dict[str, Any]] = []
    configured = dict(values)
    for setting in SETTINGS:
        if has_mounted_secret(setting):
            configured[setting.key] = True
    for key, label, required, fields in (
        ("sign_in", "Account mail links", True, ("web_base_url",)),
        (
            "execution",
            "Agent execution",
            True,
            ("control_signing_secret",),
        ),
        ("credentials", "User connections", True, ("source_control_encryption_key",)),
        (
            "github",
            "GitHub account connections",
            False,
            (
                "github_app_id",
                "github_app_client_id",
                "github_app_client_secret",
                "github_app_install_url",
                "github_app_private_key",
                "source_control_encryption_key",
            ),
        ),
        (
            "gitlab",
            "GitLab account connections",
            False,
            (
                "gitlab_client_id",
                "gitlab_client_secret",
                "gitlab_redirect_uri",
                "source_control_encryption_key",
            ),
        ),
        (
            "mcp_github",
            "GitHub MCP browser sign-in",
            False,
            ("mcp_github_client_id", "mcp_github_client_secret", "source_control_encryption_key"),
        ),
        ("compute", "Compute credential storage", False, ("compute_encryption_key",)),
    ):
        missing = [
            {"key": field, "label": SETTINGS_BY_KEY[field].label}
            for field in fields
            if not configured[field]
        ]
        # A shared encryption key alone does not mean an optional provider is enabled.
        started = any(values[field] for field in fields if field != "source_control_encryption_key")
        groups.append(
            {
                "key": key,
                "label": label,
                "required": required,
                "configured": not missing,
                "needs_setup": bool(missing) and (required or started),
                "missing": missing,
            }
        )
    root_key = settings_root_key()
    bootstrap_missing = []
    if len(root_key.encode()) < 32:
        bootstrap_missing.append(
            {"key": "AGENT_SETTINGS_ENCRYPTION_KEY", "label": "Settings encryption root key"}
        )
    return {
        "required": bool(bootstrap_missing) or any(group["needs_setup"] for group in groups),
        "groups": groups,
        "bootstrap_missing": bootstrap_missing,
    }


def get_setting(key: str) -> SettingValue:
    """Read the current snapshot, or a pre-startup/test default."""
    setting = SETTINGS_BY_KEY[key]
    with _lock:
        if _values is not None:
            return _values[key]
    if setting.env:
        raw = os.environ.get(setting.env)
        if raw:
            if setting.kind == "integer":
                return int(raw)
            if setting.kind == "number":
                return float(raw)
            if setting.kind == "boolean":
                return raw.lower() in {"true", "1", "yes"}
            return raw
    return setting.default


def integer_setting(key: str) -> int:
    """Read an integer setting."""
    return int(get_setting(key))


def number_setting(key: str) -> float:
    """Read a numeric setting."""
    return float(get_setting(key))


def text_setting(key: str) -> str:
    """Read a text setting."""
    return str(get_setting(key))


def boolean_setting(key: str) -> bool:
    """Read a boolean setting."""
    return bool(get_setting(key))


def application_name() -> str:
    """The deployment's application name, as the web app and every text users read show it."""
    return text_setting("site.app_name").strip() or str(SETTINGS_BY_KEY["site.app_name"].default)


def setting_env(name: str, default: str | None = None) -> str | None:
    """Read a setting, or an unregistered variable, by its environment name."""
    setting = _SETTINGS_BY_ENV.get(name)
    with _lock:
        if _values is not None and setting is not None:
            value = _values[setting.key]
            return str(value).lower() if isinstance(value, bool) else str(value)
    return os.environ.get(name, default)


def public_api_url() -> str:
    """This API's configured public base URL without a trailing slash, or ``""``.

    Read from the operator's setting only, never from request headers. Anything but an absolute
    HTTP(S) URL without credentials, query or fragment answers ``""``.
    """
    from urllib.parse import urlsplit

    raw = (setting_env("AGENT_PUBLIC_API_URL") or "").strip().rstrip("/")
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        return ""
    return raw


def settings_environment() -> dict[str, str]:
    """Build a provider configuration mapping from bootstrap and saved settings."""
    result = dict(os.environ)
    with _lock:
        if _values is not None:
            for env, setting in _SETTINGS_BY_ENV.items():
                value = _values[setting.key]
                result[env] = str(value).lower() if isinstance(value, bool) else str(value)
    return result


def default_execution_profile() -> ExecutionProfile:
    """Return the deployment policy for newly created root threads.

    An invalid value refuses job creation instead of silently weakening to the trusted profile.
    """
    raw = (
        settings_environment().get(ENV_DEFAULT_EXECUTION_PROFILE) or ExecutionProfile.TRUSTED_V1
    ).strip()
    try:
        return ExecutionProfile(raw)
    except ValueError as exc:
        allowed = ", ".join(profile.value for profile in ExecutionProfile)
        raise ValueError(
            f"{ENV_DEFAULT_EXECUTION_PROFILE} must be one of: {allowed}; got {raw!r}"
        ) from exc


def attachment_max_files() -> int:
    """Read how many files one message can carry."""
    return integer_setting("attachments.max_files")


def attachment_max_file_bytes() -> int:
    """Read the per-file upload limit."""
    return integer_setting("attachments.max_file_bytes")


def attachment_max_total_bytes() -> int:
    """Read the bytes that the files of one message can total."""
    return integer_setting("attachments.max_total_bytes")


def attachment_staged_retention_hours() -> int:
    """Read how long an upload that no message took is kept."""
    return integer_setting("attachments.staged_retention_hours")


def attachment_max_user_bytes() -> int:
    """Read the ceiling on everything one owner's uploads keep stored."""
    return integer_setting("attachments.max_user_bytes")


def skill_max_bytes() -> int:
    """Read the active editor/import byte limit within the fixed schema cap."""
    return integer_setting("skills.max_skill_bytes")


def skill_max_selection_bytes() -> int:
    """Read the combined instruction quota for one turn and account defaults."""
    return integer_setting("skills.max_selection_bytes")


def skill_max_selected() -> int:
    """Read how many skills one turn may select."""
    return integer_setting("skills.max_selected")


def skill_max_library() -> int:
    """Read the quota for live entries in an owner's library."""
    return integer_setting("skills.max_library")


def weak_credentials() -> list[str]:
    """Name ``ADMIN_TOKEN`` if it is weak: refusing it would be a silent lock-out."""
    admin = (os.environ.get("ADMIN_TOKEN") or "").strip()
    return ["ADMIN_TOKEN"] if admin and len(admin.encode()) < MINIMUM_CREDENTIAL_BYTES else []


#: Keys a new deployment needs and nobody has to choose, generated only into the first settings row.
GENERATED_ON_FIRST_START = (
    "control_signing_secret",
    "source_control_encryption_key",
    "compute_encryption_key",
)


def first_settings() -> tuple[dict[str, Any], list[str]]:
    """The first settings row: the environment's import, plus the names of the keys it lacks.

    Without a settings root key no key can be stored, and the row is never seeded again. So one
    is refused: a row with empty keys would stop every later start, whatever is set by then.
    """
    if len(settings_root_key().encode()) < MINIMUM_CREDENTIAL_BYTES:
        raise SettingsEncryptionError(
            f"AGENT_SETTINGS_ENCRYPTION_KEY must be set to at least {MINIMUM_CREDENTIAL_BYTES} "
            "bytes before the first start; generate one with `openssl rand -base64 32`"
        )
    encoded = initial_settings()
    generated = []
    for key in GENERATED_ON_FIRST_START:
        setting = SETTINGS_BY_KEY[key]
        if not encoded.get(key):
            encoded[key] = _encode(setting, secrets.token_hex(32))
            generated.append(setting.env or key)
    return encoded, generated


async def initialize_settings(repository: _StoredSettings, *, seed: bool = True) -> None:
    """Seed once, then adopt the database rather than reimporting the environment."""
    revision, encoded = await repository.read_settings()
    if revision < 0:
        if seed:
            values, generated = first_settings()
            revision, encoded = await repository.seed_settings(values)
            if generated:
                get_logger(__name__).info(
                    "first settings row: generated %s, which the environment did not set",
                    ", ".join(generated),
                )
        else:
            # Only the main listener seeds the row from its environment.
            # A relay racing it must never seed blank integration credentials.
            for _ in range(300):
                await asyncio.sleep(0.1)
                revision, encoded = await repository.read_settings()
                if revision >= 0:
                    break
            else:
                raise RuntimeError(
                    "The main control plane must initialize admin settings before the relay starts"
                )
    apply_settings(revision, encoded)
    for name in weak_credentials():
        get_logger(__name__).warning(
            "agent_weak_credential %s is shorter than %d bytes; "
            "replace it with a value from `openssl rand -base64 32`",
            name,
            MINIMUM_CREDENTIAL_BYTES,
            extra={"event": "agent_weak_credential", "credential": name},
        )


#: How soon a saved change reaches a process that did not save it.
SYNCHRONIZE_INTERVAL_S = 5.0
#: Longest one read may take. A connection that stopped answering would otherwise be the last read.
SETTINGS_READ_DEADLINE_S = 30.0


async def synchronize_settings(repository: _StoredSettings) -> None:
    """Refresh every listener's snapshot; failed reads retain the last committed values."""
    logger = get_logger(__name__)
    succeeded = pass_recorder()
    while True:
        await asyncio.sleep(SYNCHRONIZE_INTERVAL_S)
        try:
            with _lock:
                current_revision = _revision
            async with asyncio.timeout(SETTINGS_READ_DEADLINE_S):
                revision, encoded = await repository.read_settings(after_revision=current_revision)
            if revision >= 0:
                apply_settings(revision, encoded)
            succeeded()
        except (ValueError, SettingsEncryptionError) as exc:
            # Raised by decoding the snapshot, and worded to name a setting
            # without its value; the type alone left nothing to act on.
            logger.warning("settings synchronization failed (%s: %s)", type(exc).__name__, exc)
        except Exception as exc:
            logger.warning("settings synchronization failed (%s)", type(exc).__name__)


def reset_settings() -> None:
    """Release the process snapshot when a listener stops (also useful for test isolation)."""
    global _values, _revision
    with _lock:
        _values, _revision = None, -1
