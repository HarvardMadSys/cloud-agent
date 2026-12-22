"""Port for the persisted, deployment-wide administrator settings."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping


class SettingsRepository(Protocol):
    """Read, initialize and atomically patch the deployment's settings."""

    async def read_settings(self, *, after_revision: int = -1) -> tuple[int, dict[str, Any]]:
        """Read a newer snapshot, or ``(-1, {})`` when none is available."""
        ...

    async def seed_settings(self, values: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """Create the settings once; a racing listener's values never replace saved ones."""
        ...

    async def update_settings(
        self, changes: Mapping[str, Any], *, expected_revision: int | None = None
    ) -> tuple[int, dict[str, Any], dict[str, Any]]:
        """Atomically merge encoded changes and return revision, current and previous values.

        With ``expected_revision``, raise ``SettingsRevisionConflict`` unless
        the stored settings are still at that revision. The check holds the row
        lock, so two updates reviewed against one revision cannot both apply.
        """
        ...
