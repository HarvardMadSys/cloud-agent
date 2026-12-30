"""Saved settings for one test, through the same snapshot the control plane adopts."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent import settings

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest

    from cloud_agent.storage.assembly import Storage


def adopt_settings(monkeypatch: pytest.MonkeyPatch, values: Mapping[str, Any]) -> None:
    """Adopt ``values`` as the saved settings; the snapshot from before returns after the test."""
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    settings.apply_settings(0, values)


async def save_settings(
    storage: Storage, monkeypatch: pytest.MonkeyPatch, values: Mapping[str, Any]
) -> None:
    """Save ``values`` too, for what reads the saved settings when it needs them."""
    adopt_settings(monkeypatch, values)
    saved = settings.encode_changes(values)
    await storage.settings.seed_settings(saved)
    await storage.settings.update_settings(saved, actor_id="test", admin_ip="test")
