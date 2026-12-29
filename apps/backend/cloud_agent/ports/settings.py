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
        self,
        changes: Mapping[str, Any],
        *,
        actor_id: str,
        admin_ip: str,
        expected_revision: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Merge encoded changes and record them, in one transaction; the revision and values.

        The record says who changed what (``agent.settings.update``). An update
        that changes nothing keeps the revision and records nothing, and a
        first save of a default records nothing either.

        ``None`` returns a setting to its default and removes the stored value.

        With ``expected_revision``, raise ``SettingsRevisionConflict`` where
        somebody else changed one of these settings since that revision, as
        ``Storage.configuration`` tells it. The check holds the row lock, so
        of two updates of one setting reviewed against one revision only the
        first applies.

        Raises ``InvalidSetting`` for a value the others refuse.
        """
        ...
