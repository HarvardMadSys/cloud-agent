"""Which of a host's environment values its first complete heartbeat imports.

A host reports what its own environment would give each setting it applies
(``settings_local``). Until one report carries every such setting, each report
imports the non-default values not yet decided, as that server's admin values;
after that nothing is imported again, so an administrator's reset is never
undone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.host_settings import (
    HOST_SETTINGS_BY_KEY,
    RUNNER_SETTING_KEYS,
    SANDBOX_MANAGER_SETTING_KEYS,
    admin_values,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping


def plan_settings_import(
    row: Mapping[str, Any],
    observed: Mapping[str, int | float] | None,
    *,
    global_settings: Mapping[str, Any],
    global_exclusions: Collection[str],
) -> tuple[dict[str, Any], bool] | None:
    """``(settings_desired, settings_imported)``, or ``None``.

    ``None`` means this report imports nothing: no report, or the first import
    is complete. A value an administrator set, for this server or for every
    server, or reset, is never replaced.
    """
    if observed is None or row["settings_imported"]:
        return None
    previous = dict(load_json(row.get("settings_desired")) or {})
    excluded = set(global_exclusions) | set(row.get("settings_import_excluded") or ())
    imports = {
        key: value
        for key, value in admin_values(dict(observed)).items()
        if value != HOST_SETTINGS_BY_KEY[key].default
        and key not in previous
        and key not in global_settings
        and key not in excluded
    }
    # The sandbox manager's values reach the report only once it has answered
    # the runner, so a host with one is complete when both halves are in.
    expected = RUNNER_SETTING_KEYS | (
        SANDBOX_MANAGER_SETTING_KEYS if row.get("sandbox_manager_url") else frozenset()
    )
    return {**previous, **imports}, expected <= observed.keys()
