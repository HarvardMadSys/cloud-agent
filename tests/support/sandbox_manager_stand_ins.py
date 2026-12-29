"""Stand-ins the sandbox manager's app is built on in tests, keeping their state in memory.

:class:`SharedSupervisor` is the shared-session supervisor of one sandbox group,
whose members are ``athr_source`` and ``athr_child``. It records what it is
asked in ``calls``, and its workspace backend opens terminals that stay open
until they are killed. :func:`manager_app` builds the sandbox manager's app
over one. The terminal stand-ins record what they are sent; the later ones can
also be suspended, or stay open.
"""

from __future__ import annotations

import threading
from contextlib import nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tests.support.archive_policy import archives_turned_off
from tests.support.process_backend import ProcessBackend

from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import SandboxError, TerminalProcess
from cloud_agent_host.drivers import InputOutcome
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.supervisor.shared_session_state import (
    SharedSessionDescriptor,
    SharedSessionLease,
)

if TYPE_CHECKING:
    from httpx import AsyncClient


async def deliver_archive_policy(client: AsyncClient, token: str) -> None:
    """Send a disabled archive policy, which an app with a controller waits for to start."""
    response = await client.post(
        "/sandbox-archive-settings",
        headers={"X-Agent-Workspace-Token": token},
        json={"settings": {"enabled": False, "revision": 7}},
    )
    assert response.status_code == 200, response.text


class RecordingTerminalProcess(TerminalProcess):
    """A terminal that records its input, resizes and kill; its output ends at once."""

    def __init__(self) -> None:
        self.inputs: list[bytes] = []
        self.resizes: list[tuple[int, int]] = []
        self.killed = False

    def chunks(self):
        yield from ()

    def write(self, data: bytes) -> None:
        self.inputs.append(data)

    def resize(self, rows: int, cols: int) -> None:
        self.resizes.append((rows, cols))

    def poll(self) -> int | None:
        return 0 if self.killed else None

    def kill(self) -> None:
        self.killed = True

    def wait(self) -> int:
        return 0


class SuspendableTerminalProcess(RecordingTerminalProcess):
    """A recording terminal that can be suspended, and made to fail its resume."""

    def __init__(self, *, fail_resume: bool = False) -> None:
        super().__init__()
        self.suspended = False
        self.fail_resume = fail_resume
        self.suspend_calls = 0

    def suspend(self) -> None:
        self.suspend_calls += 1
        self.suspended = True

    def resume(self) -> None:
        self.suspended = False
        if self.fail_resume:
            raise SandboxError("resume failed after CONT")


class RunningTerminalProcess(SuspendableTerminalProcess):
    """A shell that stays open, silent, until it is killed."""

    def __init__(self) -> None:
        super().__init__()
        self._killed = threading.Event()

    def chunks(self):
        self._killed.wait(timeout=5)
        yield from ()

    def kill(self) -> None:
        super().kill()
        self._killed.set()


class _WorkspaceBackend(RetainedChatBackend):
    def __init__(self) -> None:
        self.spec = SimpleNamespace(thread_id="athr_source")
        self.manager = SimpleNamespace(
            require_network=lambda _spec: None,
            files=SimpleNamespace(import_base_bundle=self._import_base_bundle),
        )
        self.processes: list[RecordingTerminalProcess] = []
        self.imports: list[tuple[bytes, str, dict[str, str]]] = []
        self.spawned = []

    def spawn_terminal(self, spec, *, rows, cols):
        assert rows > 0 and cols > 0
        self.spawned.append(spec)
        # A shell stays open until it is killed; one that exits at once gives
        # its slot back, which is not what the capacity tests are about.
        process = RunningTerminalProcess()
        self.processes.append(process)
        return process

    @staticmethod
    def base_env():
        return {}

    def spawn(self, spec):
        self.spawned.append(spec)
        return SimpleNamespace(
            chunks=lambda: iter(()),
            kill=lambda: None,
            wait=lambda: 0,
            stderr_text=lambda: "",
        )

    def _import_base_bundle(self, _spec, bundle, *, commit: str, base_ref=None, env):
        self.imports.append((bundle.read(), commit, env))
        bundle.seek(0)


def session_descriptor(thread_id: str = "athr_source") -> SharedSessionDescriptor:
    """A live, idle member of the stand-in group, with no terminal or operation open."""
    return SharedSessionDescriptor(
        thread_id=thread_id,
        origin_thread_id="athr_source",
        sandbox_id="asbx_shared",
        generation=3,
        container_id="container-shared",
        container_name="freeinference-chat-shared",
        docker_status="running",
        running=True,
        group_busy=False,
        busy=False,
        terminal_count=0,
        operation_count=0,
        snapshotting=False,
        activation_generation=4,
        process_generation=2,
        residency_generation=7,
        resident_state="live",
        resident_slot_id=0,
        last_settled_job_id="ajob_source",
        native_session_id="native-source",
        idle_deadline_monotonic=1900.0,
        context_status="live",
    )


class QuestionlessTurn:
    """A member turn whose agent asks nothing, and with no update held back."""

    #: Its agent never says that it saved the prompt.
    saved_session_id: str | None = None

    @staticmethod
    def overdue_events(_caught_up: object) -> list[object]:
        """No update waits for its time."""
        return []

    @staticmethod
    def metered_events() -> list[object]:
        """No request meter runs beside it."""
        return []

    @staticmethod
    def take_question_change() -> bool:
        """No question opened or closed."""
        return False


class ArchiveController:
    """The archive controller of an app whose stops store nothing; it records its calls in ``events``."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.enabled = False
        self.revision: int | None = None

    def start(self) -> None:
        self.events.append("archive.start")

    def leave_checkpoints(self) -> None:
        self.events.append("archive.leave_checkpoints")

    def close(self) -> None:
        self.events.append("archive.close")

    def queue_final(self, *_args, **_kwargs) -> None:
        self.events.append("archive.final")

    def apply(self, settings):
        self.enabled = bool(settings["enabled"])
        self.revision = int(settings["revision"])
        return self.status()

    def status(self):
        return {
            "configured": self.revision is not None,
            "enabled": self.enabled,
            "running": True,
            "applied_revision": self.revision,
        }

    def prepare_final(self, *_args, **_kwargs) -> None:
        return

    def invalidate_final(self, *_args, **_kwargs) -> None:
        return

    def prepare_start(self, *_args, **_kwargs) -> None:
        return

    def complete_start(self, *_args, **_kwargs) -> None:
        return

    def prepare_markerless_final(self, *_args, **_kwargs) -> bool:
        return self.revision is not None and not self.enabled


class SharedSupervisor:
    """The shared-session supervisor of ``athr_source`` and ``athr_child``, recording its calls."""

    idle_timeout_s = 30.0

    def set_idle_timeout_s(self, idle_timeout_s: float) -> None:
        self.idle_timeout_s = idle_timeout_s

    def __init__(self, *, events: list[str] | None = None, archive_policy=None) -> None:
        self.archive_policy = archive_policy or archives_turned_off()
        self.workspace_backend = _WorkspaceBackend()
        self.calls: list[tuple] = []
        # The proof time the last backend was handed, from its admission.
        self.network_proved_at: float | None = None
        self.start_seqs: list[int | None] = []
        self.restores: list[object] = []
        self.imports = self.workspace_backend.imports
        self.started = False
        self.closed = False
        self.shutdown_stopped = False
        self.shutdown_error: Exception | None = None
        self.events = events if events is not None else []
        self.threads = {"athr_source", "athr_child"}

    def refuse_deleted(self, deleted) -> None:
        self.deleted = deleted

    def start(self):
        self.started = True
        self.events.append("supervisor.start")

    def refuse_waiting_stops(self) -> None:
        return None

    def stop_running_for_shutdown(self):
        self.events.append("supervisor.stop_running")

    def quiesce(self):
        self.events.append("supervisor.quiesce")

    def stop_all_for_shutdown(self):
        self.shutdown_stopped = True
        self.events.append("supervisor.stop_all")
        if self.shutdown_error is not None:
            raise self.shutdown_error

    def take_reported_checkpoint(self, _thread_id, _turn):
        return None

    def close(self):
        self.closed = True
        self.events.append("supervisor.close")

    @property
    def archive_markerless_prepare_hook(self):
        return self.archive_policy.markerless_final

    def owns(self, thread_id: str) -> bool:
        return thread_id in self.threads

    def holding(self, _origin_thread_id: str):
        return nullcontext(True)

    def status(self, thread_id: str):
        if not self.owns(thread_id):
            raise SandboxError("unknown member")
        return session_descriptor(thread_id)

    def workspace_held(self, _thread_id: str) -> bool:
        return False

    def inventory(self, *, background_recovery=False):
        return [session_descriptor("athr_source"), session_descriptor("athr_child")], ()

    def list_for_thread(self, thread_id: str):
        if not self.owns(thread_id):
            raise SandboxError("unknown member")
        return [session_descriptor("athr_source"), session_descriptor("athr_child")]

    def register_manifest(self, spec, members, *, expected_container_id=None, wait_until=None):
        self.calls.append(("manifest", spec, members, expected_container_id))
        self.threads.update(member.thread_id for member in members)
        return []

    def ensure_resident(
        self, thread_id, token, launch, profiling=None, *, borrow_only=False, stages=None
    ):
        self.calls.append(("resident", thread_id, profiling))
        return session_descriptor(thread_id)

    def borrowed_secrets(self, _thread_id, _token):
        return {}

    def acquire(
        self,
        spec,
        *,
        thread_id,
        owner,
        activation_generation,
        has_settled_context,
        manifest,
        expected_container_id=None,
        profiling=None,
        start_seq=None,
        restore=None,
        environment_snapshot=None,
        wait_until=None,
        stages=None,
    ):
        self.calls.append(("acquire", thread_id, profiling))
        self.start_seqs.append(start_seq)
        self.restores.append(restore)
        return SharedSessionLease(
            thread_id=thread_id,
            origin_thread_id=spec.thread_id,
            sandbox_id=spec.sandbox_id,
            container_id="container-shared",
            container_name=spec.container_name,
            token="lease",
            activation_generation=activation_generation,
            process_generation=1,
            context_status="live",
            resident_state="live",
            resident_slot_id=0,
            container_action="reuse",
            stages=[],
        )

    def operation_opened(
        self, thread_id: str, *, start_seq: int | None = None, reads_only: bool = False
    ):
        self.calls.append(("operation_opened", thread_id))
        self.start_seqs.append(start_seq)
        return "operation-token", session_descriptor(thread_id)

    def operation_closed(self, thread_id: str, token: str):
        self.calls.append(("operation_closed", thread_id, token))
        return session_descriptor(thread_id)

    def terminal_opened(self, thread_id: str, *, start_seq: int | None = None):
        self.calls.append(("terminal_opened", thread_id))
        self.start_seqs.append(start_seq)
        return "terminal-token", session_descriptor(thread_id)

    def terminal_closed(self, thread_id: str, token: str, **kwargs):
        self.calls.append(("terminal_closed", thread_id, token, kwargs))
        return session_descriptor(thread_id)

    def backend(self, thread_id: str, *, network_proved_at: float | None = None):
        assert self.owns(thread_id)
        self.calls.append(("backend", thread_id))
        self.network_proved_at = network_proved_at
        return self.workspace_backend

    def pending_questions(self, thread_id: str, *, owner: str):
        self.calls.append(("questions", thread_id, owner))
        return [
            {
                "request_id": "request-one",
                "questions": [
                    {
                        "id": "approach",
                        "header": "Approach",
                        "question": "Choose an approach",
                        "multiple": False,
                        "options": [{"label": "First", "description": "First option"}],
                        "allow_custom": True,
                    }
                ],
            }
        ]

    def answer_question(self, thread_id: str, **kwargs):
        self.calls.append(("answer_question", thread_id, kwargs))
        return InputOutcome(
            kwargs["owner"] == "attempt:1", None if kwargs["owner"] == "attempt:1" else "turn_ended"
        )


def manager_app(supervisor: SharedSupervisor):
    """The sandbox manager's app over ``supervisor``, behind ``sandbox-manager-secret``."""
    return create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="sandbox-manager-secret",
        shared_session_supervisor=supervisor,  # type: ignore[arg-type]
    )
