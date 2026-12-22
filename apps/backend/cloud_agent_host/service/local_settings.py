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

DEFAULT_LEASE_TTL_S = float(HOST_SETTINGS_BY_KEY["lease_ttl_s"].default)
DEFAULT_AGENT_TIMEOUT_S = float(HOST_SETTINGS_BY_KEY["agent_timeout_s"].default)

_SETTINGS_BY_ENV = {setting.env: setting for setting in HOST_SETTINGS}


def _local_whole_number(name: str, env: Mapping[str, str] | None = None) -> int:
    """This host's own value of ``name``, or the default for one outside the setting's bounds.

    Only a bootstrap value: an admin's value replaces it on the first answer.
    An unusable local value therefore falls back to the default rather than
    failing every turn, or keeping this host from advertising shared-live
    sandboxes at all.
    """
    setting = _SETTINGS_BY_ENV[name]
    source = env if env is not None else os.environ
    raw = (source.get(name) or "").strip()
    if not raw:
        return setting.default
    try:
        value: int | None = int(raw)
    except ValueError:
        value = None
    if value is None or not setting.accepts(value):
        unit = "" if setting.unit == "count" else f" of {setting.unit}"
        print(
            f"ignoring {name}={raw!r}: not a whole number{unit} from "
            f"{setting.minimum} through {setting.maximum}",
            file=sys.stderr,
        )
        return setting.default
    return value


def _local_number(name: str) -> float:
    """This host's own value of ``name``, falling back rather than crash-looping on a typo.

    Any number is taken, also one an admin could not set.
    """
    setting = _SETTINGS_BY_ENV[name]
    raw = os.environ.get(name)
    if not raw:
        return float(setting.default)
    try:
        return float(raw)
    except ValueError:
        print(f"ignoring {name}={raw!r}: not a number", file=sys.stderr)
        return float(setting.default)


def local_shared_resident_capacity() -> int:
    """This host's own sessions-per-sandbox value."""
    return _local_whole_number("AGENT_SHARED_RESIDENT_CAPACITY")


def source_import_max_bytes(env: Mapping[str, str] | None = None) -> int:
    """This host's cap on one first-turn checkout: working tree plus the fetched Git objects."""
    return _local_whole_number("AGENT_SOURCE_IMPORT_MAX_MIB", env) * 1024 * 1024


def _local_agent_timeout_s() -> float:
    """Read ``AGENT_TIMEOUT_S``, the turn limit until a settings answer replaces it."""
    return _local_number("AGENT_TIMEOUT_S")


def _chat_idle_timeout_s() -> float:
    """Read the one product-level chat inactivity clock.

    This controls the delay before an otherwise-settled chat container is
    stopped. Agent-turn and terminal limits are independent watchdogs and must
    never be used to decide that a healthy chat is inactive.
    """
    return _local_number("AGENT_CHAT_IDLE_TIMEOUT_S")


def sandbox_resource_setting(key: str, settings: Mapping[str, float]) -> int:
    """Read a bounded whole-number resource policy, preserving a zero disk quota."""
    setting = HOST_SETTINGS_BY_KEY[key]
    value = settings.get(key)
    if value is None:
        raw = os.environ.get(setting.env)
        try:
            value = int(raw) if raw else setting.default
        except ValueError as exc:
            raise ValueError(f"{setting.label} must be a whole number") from exc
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


def _new_sandbox_storage_error(job: ClaimedJob, settings: Mapping[str, float] | None) -> str | None:
    if job.thread_sandbox:
        return None
    minimum = (settings or {}).get("storage_min_available_mib")
    if minimum is None:
        minimum = _local_number("AGENT_STORAGE_MIN_AVAILABLE_MIB")
    return new_sandbox_storage_error(minimum_mib=minimum)


def _runner_local_settings(
    agent_timeout_s: float, lease_ttl: float = DEFAULT_LEASE_TTL_S
) -> dict[str, float]:
    """This host's own value for each setting the runner applies.

    Bootstrap values, used only until the first settings answer, and reported
    so the host's first complete heartbeat can import them.
    ``agent_timeout_s`` and ``lease_ttl`` were already read from
    ``AGENT_TIMEOUT_S`` and ``AGENT_LEASE_TTL`` or their flags. The admin
    settings replace every value, including defaults, once adopted.
    """
    return {
        "agent_timeout_s": agent_timeout_s,
        "lease_ttl_s": lease_ttl,
        "chat_idle_timeout_s": _chat_idle_timeout_s(),
        "source_import_max_mib": source_import_max_bytes() // (1024 * 1024),
        "storage_min_available_mib": _local_number("AGENT_STORAGE_MIN_AVAILABLE_MIB"),
        "shared_resident_capacity": local_shared_resident_capacity(),
        **{
            key: sandbox_resource_setting(key, {})
            for key in ("sandbox_cpu_millicores", "sandbox_memory_mib", "sandbox_disk_mib")
        },
    }
