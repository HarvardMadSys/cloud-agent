"""What a runner hands its Sandbox Manager about the host, and a manager that lists all it can."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from tests.support.manager_snapshots import SnapshotController

from cloud_agent_host.container.chat_sandbox_listing import UnreadableSandbox

if TYPE_CHECKING:
    from fastapi import FastAPI

#: A run as the control plane describes it to a runner.
RUN = {
    "run_id": "run-1",
    "operations": ["chat_turn"],
    "expires_at": "2099-01-01T00:00:00+00:00",
    "config_version": 7,
    "max_operations": 5,
    "target": {"host": "host-a"},
}
PROFILING_POLICY = {"mode": "admin", "revision": 7, "run": None}
ARCHIVE_POLICY = {"enabled": False, "revision": 7}

USAGE = {"schema_version": 1, "source": "docker-stats", "sample_age_ms": 12.5, "pids": None}
CHECKPOINT = {"checkpoint_id": "c" * 32, "durations_ms": {"commit": 7}, "version_id": None}
INCIDENT = {"incident_id": "incident-1", "kind": "oom_kill", "details": {"slot": 0}}
UNREADABLE = UnreadableSandbox(
    container_id="container-odd",
    name="chat-odd",
    sandbox_id="asbx_odd",
    generation="two",
    reason="its generation is no number",
)
ASIDE = {
    "sandbox_id": "asbx_aside",
    "origin_thread_id": "athr_aside",
    "generation": 2,
    "container_id": "container-aside",
    "running": False,
}


class ServingController(SnapshotController):
    """An archive controller that reports as one whose archives are on once a policy enables them."""

    def status(self) -> dict[str, Any]:
        """As ``SandboxArchiveController.status`` does, which names fewer fields while off."""
        if not self.enabled:
            return super().status()
        counts = {"pending": 1, "uploaded": 2, "failed": 0}
        return {
            "enabled": True,
            "running": True,
            **counts,
            "phases": {"final": dict(counts)},
            "configured": True,
            "applied_revision": self.revision,
        }


def list_everything(app: FastAPI) -> list[Any]:
    """Give ``app`` something for every part of its inventory; the incidents it was told to forget."""
    context = app.state.context
    supervisor = context.supervisor
    observed = supervisor.inventory()[0]
    supervisor.inventory = lambda *, background_recovery=False: (observed, (UNREADABLE,))
    forgotten: list[Any] = []

    def annotate(rows: list[dict[str, Any]], _groups: Any, *, complete: bool) -> None:
        for row in rows:
            row["incidents"] = [INCIDENT] if complete else []

    context.incidents = SimpleNamespace(annotate=annotate, confirm=forgotten.append)
    context.resource_collector = SimpleNamespace(
        sync_targets=lambda _rows: None, latest=lambda _container_id: dict(USAGE)
    )
    context.checkpoint_store = SimpleNamespace(
        latest=lambda _sandbox_id: SimpleNamespace(as_dict=lambda: dict(CHECKPOINT))
    )
    context.deletion_backup = SimpleNamespace(aside=SimpleNamespace(rows=lambda: [dict(ASIDE)]))
    return forgotten
