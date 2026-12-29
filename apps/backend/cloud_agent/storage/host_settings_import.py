"""Which of a host's environment values a heartbeat imports as its admin values.

A host's first complete report imports its non-default values once, so an
administrator's later reset is never undone. A former default is not imported: a
host of an earlier release reports it, and nobody chose it.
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

#: Who the audit trail names for the values a heartbeat imports.
SETTINGS_IMPORT_ACTOR = "service:host-settings-import"


def plan_settings_import(
    row: Mapping[str, Any],
    observed: Mapping[str, int | float] | None,
    *,
    global_settings: Mapping[str, Any],
    global_exclusions: Collection[str],
) -> tuple[dict[str, Any], bool] | None:
    """``(settings_desired, settings_imported)``, or ``None``.

    ``None`` means this report imports nothing: there is no report, or the
    first import is complete. The import is complete once the report carries
    every runner setting and, on a host with a sandbox manager, every setting
    the sandbox manager applies: those arrive once it has answered the runner.
    """
    if observed is None or row["settings_imported"]:
        return None
    previous = dict(load_json(row.get("settings_desired")) or {})
    excluded = set(global_exclusions) | set(row.get("settings_import_excluded") or ())
    imports = {
        key: value
        for key, value in admin_values(dict(observed)).items()
        if value
        not in (
            HOST_SETTINGS_BY_KEY[key].default,
            *HOST_SETTINGS_BY_KEY[key].former_defaults,
        )
        and key not in previous
        and key not in global_settings
        and key not in excluded
    }
    expected = RUNNER_SETTING_KEYS | (
        SANDBOX_MANAGER_SETTING_KEYS if row.get("sandbox_manager_url") else frozenset()
    )
    return {**previous, **imports}, expected <= observed.keys()
