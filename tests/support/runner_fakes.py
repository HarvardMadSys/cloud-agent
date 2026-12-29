"""Stand-ins for the runner's background workers, shared by runner service tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY


class NoRuntimeDownloads:
    """A download worker with nothing to hold and no thread."""

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def apply(self, _targets: object) -> None:
        pass

    def report(self) -> list[dict[str, object]]:
        return []

    def targets(self) -> frozenset[tuple[str, str]]:
        return frozenset()

    def registry_report(self) -> dict[str, str]:
        return {"runtime_registry_url": ""}

    def set_registry(self, _registry: str) -> bool:
        return False


class SettingsSandboxManager:
    """A sandbox manager that serves chats and confirms the settings the control plane owns."""

    def __init__(self, **_kwargs: Any) -> None:
        pass

    def ready(self) -> bool:
        return True

    def list(self) -> None:
        raise SandboxManagerError(503, "nothing is observed here")

    def observe(self) -> None:
        self.list()

    def apply_host_settings(self, settings: dict[str, int]) -> dict[str, object]:
        return {"applied": dict(settings), "local": {}}

    def apply_sandbox_archive_settings(self, settings: dict[str, Any]) -> dict[str, int]:
        return {"applied_revision": int(settings["revision"])}

    def close(self) -> None:
        pass


def lease_heart(**changes: Any) -> SimpleNamespace:
    """A turn's heartbeat whose lease holds, with ``changes``."""
    ttl = HOST_SETTINGS_BY_KEY["lease_ttl_s"].default
    state = {"cancel_requested": False, "lease_lost": False, "ttl": ttl}
    return SimpleNamespace(**{**state, "let_lease_end": lambda: None, **changes})
