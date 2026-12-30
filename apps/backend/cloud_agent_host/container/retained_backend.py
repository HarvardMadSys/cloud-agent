"""One retained chat container presented through the runner's sandbox contract."""

from __future__ import annotations

import secrets
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    CHAT_WORKDIR,
    ChatSandboxSpec,
)
from cloud_agent_host.container.environment_process import ActionUser, EnvironmentProcess
from cloud_agent_host.container.sandbox import (
    DownloadsRead,
    SandboxBackend,
    SandboxError,
    SandboxProcess,
    SandboxSpec,
    TerminalProcess,
)
from cloud_agent_host.container.sandbox_preflight import preflight
from cloud_agent_host.network.network_guard import GUARD_RECHECK_S

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_shared.operation_profiling import StageObserver


#: How long a turn's commands rely on a proof that the group bridge is in place: as long as the host
#: guard trusts its own last verification.
TURN_NETWORK_PROOF_S = GUARD_RECHECK_S


def _in_workspace(workdir: str) -> bool:
    return workdir == CHAT_WORKDIR or workdir.startswith(CHAT_WORKDIR + "/")


class RetainedChatBackend(SandboxBackend):
    """Run runtime parsing, setup, patch building and Agent CLIs through ``docker exec``."""

    name = "retained-container"

    def __init__(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        *,
        network_proved_at: float | None = None,
    ) -> None:
        self.manager = manager
        self.spec = spec
        self.image = spec.sandbox_image_digest or manager.backend.image
        self.runtime = manager.backend.runtime
        # Monotonic time the group bridge was last proved; ``None`` checks before every command.
        self._network_proved_at = network_proved_at

    def sandbox_metadata(self) -> dict[str, str]:
        """Describe the retained lifecycle beside the backend's own metadata."""
        return {
            **self.manager.backend.sandbox_metadata(),
            "sandbox_lifecycle": "restartable",
            "sandbox_id": self.spec.sandbox_id,
        }

    def version_stamp(
        self, *, downloads: DownloadsRead = "recent", inspect: bool = True
    ) -> dict[str, Any]:
        """Return a stamp that describes the retained image, not today's image."""
        stamp = self.manager.backend.version_stamp(downloads=downloads, inspect=inspect)
        if self.spec.sandbox_image_digest:
            stamp = {
                **stamp,
                "sandbox_image_digest": self.spec.sandbox_image_digest,
            }
        if self.spec.runtime_version:
            versions = dict(stamp.get("runtime_versions") or {})
            versions[self.spec.runtime_id] = self.spec.runtime_version
            available = dict(stamp.get("runtime_versions_available") or {})
            available[self.spec.runtime_id] = [self.spec.runtime_version]
            stamp = {
                **stamp,
                "runtime_versions": versions,
                "runtime_versions_available": available,
            }
        return stamp

    def base_env(self) -> dict[str, str]:
        """Return the underlying backend's hermetic sandbox environment."""
        return self.manager.backend.base_env()

    def has_binary(self, name: str) -> bool:
        """Check for one binary inside the exact retained container."""
        if not name or "\x00" in name:
            return False
        result = self.manager.exec_capture(
            self.spec,
            ["/bin/sh", "-c", 'command -v -- "$1" >/dev/null 2>&1', "sh", name],
            timeout_s=30,
        )
        return result.returncode == 0

    def require_network(self, *, observer: StageObserver | None = None) -> None:
        """Prove the container is on its guarded group bridge before running anything.

        The activation's or admission's proof, and each one made here, stands for
        :data:`TURN_NETWORK_PROOF_S`. A backend built without a proof checks before every command.
        """
        proved_at = self._network_proved_at
        if proved_at is not None and time.monotonic() - proved_at < TURN_NETWORK_PROOF_S:
            return
        started = time.monotonic()
        self.manager.require_network(self.spec, observer=observer)
        if proved_at is not None:
            self._network_proved_at = started

    def spawn(self, spec: SandboxSpec) -> SandboxProcess:
        """Execute one Agent CLI or bounded command in the retained container."""
        if not _in_workspace(spec.workdir):
            raise SandboxError("retained command must run in the chat workspace")
        self.require_network()
        pidfile = f"{ACTIVATION_TMPFS}/command-{secrets.token_hex(16)}.pid"
        return self.manager.spawn(
            self.spec,
            spec.argv,
            env=dict(spec.env),
            workdir=spec.workdir,
            live_input=spec.live_input,
            user_uid=self.manager.backend.uid,
            user_gid=self.manager.backend.gid,
            process_pidfile=pidfile,
            offline=spec.offline,
        )

    def spawn_environment_script(
        self, *, phase: str, script: str, env: dict[str, str]
    ) -> SandboxProcess:
        """Run an environment phase under its own non-root identity."""
        return EnvironmentProcess(self, phase=phase, script=script, env=env)

    def spawn_terminal(self, spec: SandboxSpec, *, rows: int, cols: int) -> TerminalProcess:
        """Open an interactive PTY in this chat's retained workspace."""
        if not _in_workspace(spec.workdir):
            raise SandboxError("retained terminal must run in the chat workspace")
        user = None
        if "AGENT_ACTION_UID" in spec.env:
            user = ActionUser(self, int(spec.env["AGENT_ACTION_UID"]))
        return self.manager.terminals.spawn(
            self.spec,
            env=spec.env,
            workdir=spec.workdir,
            rows=rows,
            cols=cols,
            argv=spec.argv if len(spec.argv) > 1 or spec.member_slot is not None else None,
            user=user,
            member_slot=spec.member_slot,
        )

    def check_ready(self) -> None:
        """Run the whole ``preflight`` on the container backend behind this chat, network included."""
        preflight(self.manager.backend)
