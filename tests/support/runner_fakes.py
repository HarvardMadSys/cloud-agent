"""Stand-ins for the runner's background workers, shared by runner service tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.turn_endings import Tries, fails_instead
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_members import SETTLE
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY

if TYPE_CHECKING:
    from unittest.mock import Mock

    from cloud_agent_host.claimed_job import ClaimedJob

#: The attempt that fails a turn whose request was never answered, or whose sandbox ended.
LAST_UNANSWERED_ATTEMPT = 3
#: The same for a sandbox that had no process left.
LAST_FULL_SANDBOX_ATTEMPT = 5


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


def tries_of(job: ClaimedJob) -> Tries:
    """What the control plane reads of the attempts of ``job``."""
    return Tries(
        attempt_no=job.attempt_no, unserved=job.unserved_attempts, unserved_s=job.unserved_s
    )


def decide_retries(control: Mock, job: ClaimedJob) -> None:
    """Have the stand-in ``control`` decide by the real rules whether ``job`` is tried again."""
    control.start_failed.side_effect = lambda reason: not fails_instead(reason, tries_of(job))


def settlements(supervisor: Mock) -> list[Any]:
    """The settlements among the steps that a turn sent to its stand-in sandbox manager."""
    return [step for step in supervisor.send_step.call_args_list if step.args[0] is SETTLE]


def lose_first_settlement(supervisor: Mock, lost: Exception, answer: dict[str, Any]) -> None:
    """Fail the first settlement with ``lost`` and answer the next; other steps succeed."""
    answers = iter([lost, answer])

    def send_step(call: object, *_asked: object, **_options: object) -> dict[str, Any]:
        given = next(answers) if call is SETTLE else {}
        if isinstance(given, Exception):
            raise given
        return given

    supervisor.send_step.side_effect = send_step
