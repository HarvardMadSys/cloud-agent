"""This host's own value for a runtime setting, before an admin value arrives."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from cloud_agent_host.storage_admission import new_sandbox_storage_error
from cloud_agent_shared.host_settings import HOST_SETTINGS, HOST_SETTINGS_BY_KEY

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_shared.host_settings import HostSetting

DEFAULT_LEASE_TTL_S = float(HOST_SETTINGS_BY_KEY["lease_ttl_s"].default)
DEFAULT_AGENT_TIMEOUT_S = float(HOST_SETTINGS_BY_KEY["agent_timeout_s"].default)

_MIB = 1024 * 1024
_SETTINGS_BY_ENV = {setting.env: setting for setting in HOST_SETTINGS}
#: Settings whose local value may be any number, also one an admin could not set.
_ANY_NUMBER = frozenset({"agent_timeout_s", "chat_idle_timeout_s", "storage_min_available_mib"})
#: Sandbox limits a turn is refused for when the value it would use is not usable, rather than
#: given a limit nobody chose.
_REFUSED_WHEN_UNUSABLE = frozenset(
    {"sandbox_cpu_millicores", "sandbox_memory_mib", "sandbox_disk_mib"}
)
#: What the runner reports as its own values, besides the turn limit and lease its arguments set.
_LOCAL_KEYS = (
    "chat_idle_timeout_s",
    "source_import_max_mib",
    "storage_min_available_mib",
    "shared_resident_capacity",
    "sandbox_cpu_millicores",
    "sandbox_memory_mib",
    "sandbox_disk_mib",
)


def host_setting(key: str, settings: Mapping[str, float] | None) -> float:
    """The turn's value of ``key``, else this host's environment value, else its default.

    ``settings`` are the turn's, or None where there is no turn yet. A sandbox limit that is not
    a whole number within its bounds raises ``ValueError``.
    """
    setting = HOST_SETTINGS_BY_KEY[key]
    value = (settings or {}).get(key)
    if value is None:
        value = _environment_value(setting.env)
    if key in _REFUSED_WHEN_UNUSABLE:
        return _whole_number_within_bounds(setting, value)
    return value


def container_limits(settings: Mapping[str, float]) -> tuple[str, str, int]:
    """The memory, CPU and disk limits that ``settings`` give a new sandbox."""
    return (
        f"{int(host_setting('sandbox_memory_mib', settings))}m",
        f"{host_setting('sandbox_cpu_millicores', settings) / 1000:g}",
        int(host_setting("sandbox_disk_mib", settings)),
    )


def _environment_value(name: str) -> float:
    """This host's own value of the setting whose variable is ``name``.

    The setting decides what an unusable value does. A number in ``_ANY_NUMBER`` is taken as
    it is, and one that does not parse is the default. A sandbox limit that does not parse is
    refused. Any other setting is a whole number within its bounds, or the default: an admin's
    value replaces it on the first answer.
    """
    setting = _SETTINGS_BY_ENV[name]
    raw = os.environ.get(name)
    if setting.key in _ANY_NUMBER:
        if not raw:
            return float(setting.default)
        try:
            return float(raw)
        except ValueError:
            print(f"ignoring {setting.env}={raw!r}: not a number", file=sys.stderr)
            return float(setting.default)
    if setting.key in _REFUSED_WHEN_UNUSABLE:
        try:
            return int(raw) if raw else setting.default
        except ValueError as exc:
            raise ValueError(f"{setting.label} must be a whole number") from exc
    raw = (raw or "").strip()
    if not raw:
        return setting.default
    try:
        value: int | None = int(raw)
    except ValueError:
        value = None
    if value is None or not setting.accepts(value):
        unit = "" if setting.unit == "count" else f" of {setting.unit}"
        print(
            f"ignoring {setting.env}={raw!r}: not a whole number{unit} from "
            f"{setting.minimum} through {setting.maximum}",
            file=sys.stderr,
        )
        return setting.default
    return value


def _whole_number_within_bounds(setting: HostSetting, value: float) -> int:
    """``value`` as a whole number within the setting's bounds; a zero disk quota is kept."""
    try:
        checked = int(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"{setting.label} must be a whole number") from exc
    if isinstance(value, bool) or value != checked or not setting.accepts(checked):
        raise ValueError(
            f"{setting.label} must be a whole number from "
            f"{setting.minimum} through {setting.maximum} {setting.unit}"
        )
    return checked


def source_import_max_bytes(settings: Mapping[str, float]) -> int:
    """The cap on a new workspace's checkout: working tree plus the fetched Git objects."""
    return int(host_setting("source_import_max_mib", settings)) * _MIB


def low_storage_error(settings: Mapping[str, float] | None) -> str | None:
    """Why this host's storage has no room for a new sandbox now, or ``None``."""
    return new_sandbox_storage_error(
        minimum_mib=host_setting("storage_min_available_mib", settings)
    )


def _new_sandbox_storage_error(job: ClaimedJob, settings: Mapping[str, float] | None) -> str | None:
    return None if job.thread_sandbox else low_storage_error(settings)


def _runner_local_settings(
    agent_timeout_s: float, lease_ttl: float = DEFAULT_LEASE_TTL_S
) -> dict[str, float]:
    """This host's own value for each setting the runner applies, until the first answer."""
    return {
        "agent_timeout_s": agent_timeout_s,
        "lease_ttl_s": lease_ttl,
        **{key: host_setting(key, None) for key in _LOCAL_KEYS},
    }
