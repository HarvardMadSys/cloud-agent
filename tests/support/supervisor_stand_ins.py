"""Stand-ins for what the shared-session supervisor drives, keeping their state in memory.

:class:`StandInManager` is the retained-chat manager: create, start, stop and
inspect change an in-memory table, and the census, member window and guest
observer calls record what they were asked in ``events``. It is a runc host's
manager, so the steps that do nothing on one do nothing here. The transport
stand-ins open resident sessions whose turns answer native questions the test
queues, and settle as the test says.
"""

from __future__ import annotations

import contextlib
import subprocess
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.container.chat_sandbox_models import SandboxListing
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import CommandsLeft, InputOutcome
from cloud_agent_host.observe.guest_observer import (
    GuestObservation,
    GuestObserverCursor,
    GuestTurnStart,
)
from cloud_agent_host.observe.member_resources import MEMBER_WINDOW_DRIVER
from cloud_agent_host.resident.resident_transport import ResidentTransport
from cloud_agent_shared import operation_profiling

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.launch.facets import ResidentLaunch


class StandInManager:
    def __init__(self) -> None:
        self.backend = SimpleNamespace(
            uid=10001,
            gid=10001,
            image="sha256:image",
            runtime="runc",
            docker_binary="docker",
            sandbox_namespace="test",
        )
        self.items: dict[str, ChatSandboxInspection] = {}
        self.events: list[object] = []
        self.starts: list[str] = []
        # Network proofs made without a start; each start makes its own.
        self.network_proofs: list[str] = []
        self.stop_count = 0
        self.host_rule_failures = 0
        self.host_rule_checks = 0
        self.host_rule_running: list[list[ChatSandboxSpec]] = []
        self.host_rule_renewals = 0
        self.host_rule_renewal_failures = 0
        self.pruned_specs: list[ChatSandboxSpec] = []
        self.process_baseline: tuple[tuple[int, int], ...] = ((41, 400),)
        #: The CLI's own processes, as each reap that leaves no command was told of them.
        self.reaped_beside: list[tuple[tuple[int, int], ...] | None] = []
        #: What ran in a member slot before a CLI had it: the reap, and each command with its UID.
        self.member_steps: list[tuple[Any, ...]] = []
        self.initial_archive_marker: bytes | None = None
        self.exact = self  # The stand-in is its own identity gate.
        self.commands = self  # And runs its own commands.
        self.files = self.markers = self  # And keeps its own files and markers.

    @staticmethod
    def _inspection(spec: ChatSandboxSpec, *, running: bool = True) -> ChatSandboxInspection:
        return ChatSandboxInspection(
            container_id="container-shared",
            name=spec.container_name,
            status=ChatSandboxStatus.RUNNING if running else ChatSandboxStatus.STOPPED,
            running=running,
            image=spec.sandbox_image_digest or "sha256:image",
            labels=spec.docker_labels(),
            mounts=(),
            networks=("agent-net",),
        )

    def create(
        self,
        spec: ChatSandboxSpec,
        *,
        facts: Any = None,
        observer: Any = None,
    ) -> ChatSandboxInspection:
        created = spec.container_name not in self.items
        with operation_profiling.substage(observer, "container_create"):
            inspection = self.items.setdefault(spec.container_name, self._inspection(spec))
        if created and facts is not None:
            facts.note("create")
        return inspection

    def require_existing(
        self, spec: ChatSandboxSpec, *, container_id: str
    ) -> ChatSandboxInspection:
        current = self.items[spec.container_name]
        assert current.container_id == container_id
        return current

    def guest_unproven(self, _container_id: str) -> bool:
        return False

    def inspect(self, container_name: str, **_kwargs: Any) -> ChatSandboxInspection | None:
        return self.items.get(container_name)

    def list(self) -> SandboxListing:
        return SandboxListing(readable=tuple(self.items.values()))

    def run(self, *_args, **_kwargs):
        running = "\n".join(f"{x.name}\t" for x in self.items.values() if x.running)
        return SimpleNamespace(returncode=0, stdout=running)

    @property
    def network(self) -> StandInManager:
        return self

    def prepared_beside(self, _spec: ChatSandboxSpec, *, observer: Any = None) -> Any:
        """The group network these stand-ins do not model has nothing to prepare."""
        return contextlib.nullcontext()

    def network_for(self, _spec: ChatSandboxSpec) -> str:
        return "agent-net"

    def read_stopped_final_archive_marker_optional(
        self,
        _spec: ChatSandboxSpec,
        *,
        expected_container_id: str,
    ) -> bytes | None:
        del expected_container_id
        return None

    def read_running_final_archive_marker(
        self,
        _spec: ChatSandboxSpec,
        *,
        expected_container_id: str,
    ) -> bytes | None:
        del expected_container_id
        return None

    def read_initial_archive_marker(
        self,
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str,
    ) -> bytes | None:
        assert self.items[spec.container_name].container_id == expected_container_id
        return self.initial_archive_marker

    def start(
        self,
        spec: ChatSandboxSpec,
        *,
        facts: Any = None,
        observer: Any = None,
        expected_container_id: str | None = None,
        defer_network_release_on_fail_stop: bool = False,
        before_stopped_start=None,
    ) -> ChatSandboxInspection:
        del defer_network_release_on_fail_stop
        self.starts.append(spec.container_name)
        current = self.items[spec.container_name]
        if expected_container_id is not None:
            assert current.container_id == expected_container_id
        if not current.running:
            if before_stopped_start is not None:
                before_stopped_start(current)
            with operation_profiling.substage(observer, "container_start"):
                current = replace(
                    current,
                    running=True,
                    status=ChatSandboxStatus.RUNNING,
                )
                self.items[spec.container_name] = current
            if facts is not None:
                facts.note("start")
        elif facts is not None:
            with operation_profiling.substage(observer, "service_hosts_sync"):
                facts.note("reuse")
        return current

    def require_network(self, spec: ChatSandboxSpec, *, observer: Any = None) -> None:
        del observer
        self.network_proofs.append(spec.container_name)

    def stop(
        self,
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str | None = None,
        release_networks: bool = True,
    ) -> ChatSandboxInspection:
        self.stop_count += 1
        if expected_container_id is not None:
            assert self.items[spec.container_name].container_id == expected_container_id
        current = replace(
            self.items[spec.container_name],
            running=False,
            status=ChatSandboxStatus.STOPPED,
            networks=() if release_networks else self.items[spec.container_name].networks,
        )
        self.items[spec.container_name] = current
        return current

    def release_stopped_networks(
        self,
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str,
    ) -> ChatSandboxInspection:
        current = self.items[spec.container_name]
        assert current.container_id == expected_container_id
        assert current.running is False
        current = replace(current, networks=())
        self.items[spec.container_name] = current
        return current

    def prune_orphan_networks(
        self, specs: list[ChatSandboxSpec], observed: list[ChatSandboxInspection] | None = None
    ) -> None:
        self.pruned_specs = specs

    def renew_host_rules(self) -> None:
        self.host_rule_renewals += 1
        if self.host_rule_renewal_failures:
            self.host_rule_renewal_failures -= 1
            raise SandboxError("nft failed: Error: Could not process rule")

    def verify_host_rules(self, running: Any = ()) -> None:
        self.host_rule_checks += 1
        self.host_rule_running.append(list(running))
        if self.host_rule_failures:
            self.host_rule_failures -= 1
            raise SandboxError("inet cloud_agent_x is missing chain 'from_group'")

    def freeze_shared_writers(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_ids: list[int],
        token: str,
        expected_container_id: str | None = None,
    ) -> str:
        if expected_container_id is not None:
            assert self.items[spec.container_name].container_id == expected_container_id
        self.events.append(("freeze", tuple(sorted(slot_ids))))
        return f"/run/agent-activation/snapshot-{token}.pids"

    def thaw_shared_writers(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_ids: list[int],
        manifest: str,
        require_exact_census: bool = True,
        expected_container_id: str | None = None,
        until: float | None = None,
    ) -> None:
        if expected_container_id is not None:
            assert self.items[spec.container_name].container_id == expected_container_id
        self.events.append(("thaw", tuple(sorted(slot_ids)), manifest))

    def capture_member_processes(self, spec: ChatSandboxSpec, **kwargs):
        self.events.append(("census", kwargs["slot_id"]))
        return self.process_baseline

    def exec_capture(
        self, spec: ChatSandboxSpec, argv: list[str], *, user_uid: int | None = None, **_kwargs
    ) -> subprocess.CompletedProcess[bytes]:
        self.member_steps.append((user_uid, *argv))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    def reap_member_processes(self, spec: ChatSandboxSpec, *, slot_id: int, **_kwargs) -> None:
        self.member_steps.append(("reap", slot_id))

    def reap_member_processes_except(self, spec: ChatSandboxSpec, **kwargs) -> None:
        self.reaped_beside.append(kwargs["resident"])
        self.events.append(("reap-except", kwargs["slot_id"], kwargs["baseline"]))

    def reap_member_processes_leaving_commands(self, spec: ChatSandboxSpec, **kwargs) -> None:
        self.events.append(
            (
                "reap-leaving-commands",
                kwargs["slot_id"],
                kwargs["resident"],
                kwargs["baseline"],
                kwargs["started_too"],
            )
        )

    def normalize_member_files(self, spec: ChatSandboxSpec, **kwargs) -> None:
        self.events.append(("normalize", kwargs["slot_id"]))

    def begin_guest_observation(
        self,
        spec: ChatSandboxSpec,
        *,
        user_uid: int,
        measurement_id: str | None = None,
    ) -> GuestObserverCursor:
        self.events.append(("observe-begin", user_uid))
        return GuestObserverCursor(
            uid=user_uid,
            available=True,
            measurement_id=measurement_id,
        )

    def begin_guest_turn(
        self, spec: ChatSandboxSpec, *, slot_id: int, user_uid: int, measurement_id: str
    ) -> tuple[Any, GuestTurnStart]:
        """The guest's one exec before a prompt, as the steps it takes, in their order."""
        processes = self.capture_member_processes(
            spec, slot_id=slot_id, user_uid=user_uid, user_gid=self.backend.gid
        )
        cursor = self.begin_guest_observation(
            spec, user_uid=user_uid, measurement_id=measurement_id
        )
        opened = cursor.available and (
            self.member_window_request(
                spec,
                [MEMBER_WINDOW_DRIVER, "register", str(user_uid), measurement_id],
                timeout_s=2.0,
            ).returncode
            == 0
        )
        return processes, GuestTurnStart(cursor=cursor, processes=processes, window_opened=opened)

    def member_window_request(self, spec: ChatSandboxSpec, argv: list[str], *, timeout_s: float):
        """Accept the fixed window verbs without a real guest helper."""
        self.events.append(("member-window", argv[1]))
        return subprocess.CompletedProcess(args=argv, returncode=0, stdout="", stderr="")

    def finish_guest_observation(
        self,
        spec: ChatSandboxSpec,
        cursor: GuestObserverCursor | None,
        *,
        before_release: Callable[[GuestObservation], None] | None = None,
    ) -> GuestObservation:
        self.events.append(("observe-finish", None if cursor is None else cursor.uid))
        observation = self.drained_observation(cursor)
        if before_release is not None:
            before_release(observation)
        return observation

    def member_window_journal_delta(
        self, spec: ChatSandboxSpec, cursor: GuestObserverCursor
    ) -> tuple[bytes, int]:
        """A journal that nothing is written to."""
        return b"", cursor.offset

    def drained_observation(self, _cursor: GuestObserverCursor | None) -> GuestObservation:
        """What the turn's drain reads: here, a whole slice without a record."""
        return GuestObservation(
            source="kata-guest-ebpf-v1",
            complete=True,
            lost_events=0,
            truncated=False,
        )

    def warm_guest_observer(self, spec: ChatSandboxSpec, container_id: str) -> None:
        """A runc container has no guest observer to start."""

    @property
    def proven(self) -> StandInManager:
        """The stand-in is its own store of proofs, and keeps none."""
        return self

    def standing_proof(self, spec: ChatSandboxSpec) -> None:
        """No network proof to stand on."""

    def get(self, spec: ChatSandboxSpec) -> None:
        """No container is proven."""

    def container(self, _container_id: str) -> None:
        """No container is proven."""

    def holds_helper(self, proven: None, key: str) -> bool:
        """The stand-in's container already holds every helper a launch installs."""
        return True

    def tool_mark_reader(self, spec: ChatSandboxSpec) -> None:
        """The stand-in's members leave no hook marks to read."""


class StandInTurn:
    def __init__(self) -> None:
        self.interrupted = False
        self.questions: list[dict[str, Any]] = []
        self.question_answers: list[tuple[str, dict[str, list[str]], bool]] = []
        self.left = CommandsLeft.NONE

    def interrupt(self) -> None:
        self.interrupted = True

    def commands_left(self) -> CommandsLeft:
        return self.left

    def pending_questions(self) -> list[dict[str, Any]]:
        return self.questions

    def answer_question(
        self, request_id: str, answers: dict[str, list[str]], *, reject: bool = False
    ) -> InputOutcome:
        claim = self.claim_question_answer(request_id, answers, reject=reject)
        if isinstance(claim, InputOutcome):
            return claim
        return self.deliver_question_answer(claim)

    def claim_question_answer(
        self, request_id: str, answers: dict[str, list[str]], *, reject: bool = False
    ) -> tuple[str, dict[str, list[str]], bool] | InputOutcome:
        if all(question["request_id"] != request_id for question in self.questions):
            return InputOutcome(False, "refused")
        self.questions = [
            question for question in self.questions if question["request_id"] != request_id
        ]
        return request_id, answers, reject

    def deliver_question_answer(
        self, claim: tuple[str, dict[str, list[str]], bool]
    ) -> InputOutcome:
        request_id, answers, reject = claim
        self.question_answers.append((request_id, answers, reject))
        return InputOutcome(True)


class StandInTransport:
    retire_after_turn = False
    resident_processes: tuple[tuple[int, int], ...] | None = None

    #: As ``ResidentTransport`` says of a kept sign-in it could not take in.
    kept_login_failed = False

    def __init__(self, launch: ResidentLaunch) -> None:
        self.launch = launch
        self.native_session_id = launch.native_session_id or "native-child"
        self.alive = True
        self.turns: list[StandInTurn] = []

    def compatible_with(self, launch: ResidentLaunch) -> bool:
        # Mirror ResidentTransport: the renewable credential and its generation
        # are not ordinary config equality. The supervisor must separately
        # force a restart when the residency fence rotates. It compares the
        # native session too, which a process opened for a new chat lacks here.
        return (
            replace(
                self.launch,
                native_session_id=launch.native_session_id,
                credential=launch.credential,
                residency_generation=launch.residency_generation,
            )
            == launch
        )

    def incompatible_fields(self, launch: ResidentLaunch) -> tuple[str, ...]:
        # Name what differs the way ResidentTransport does.
        held = ResidentTransport(launch=self.launch, session=SimpleNamespace())
        return held.incompatible_fields(launch)

    def reserve(self) -> bool:
        return self.alive

    def close(self) -> None:
        self.alive = False

    def close_cli(self) -> None:
        self.alive = False

    def end_left_commands(self) -> None:
        """A stand-in's agent leaves nothing."""

    def start_turn(self, **_kwargs) -> StandInTurn:
        turn = StandInTurn()
        self.turns.append(turn)
        return turn


class StandInTransportFactory:
    def __init__(self) -> None:
        self.opened: list[ResidentLaunch] = []
        self.transports: list[StandInTransport] = []
        #: What was asked to be removed: from which sandbox, for which Fork, and whose.
        self.cleared: list[tuple[str, str, str]] = []

    def open(
        self, spec: ChatSandboxSpec, launch: ResidentLaunch, *, deadline=None, **options
    ) -> StandInTransport:
        self.opened.append(launch)
        transport = StandInTransport(launch)
        self.transports.append(transport)
        return transport

    def fork_native(self, *_args, **_kwargs) -> str:
        raise AssertionError("this test did not configure native fork behavior")

    def forget_fork(self, spec: ChatSandboxSpec, operation_id: str, target_thread_id: str) -> None:
        self.cleared.append((spec.sandbox_id, operation_id, target_thread_id))

    def remove_other_homes(self, spec: ChatSandboxSpec, thread_id: str) -> None:
        self.cleared.append((spec.sandbox_id, "others", thread_id))


def sample_and_checkpoint(supervisor: Any) -> int:
    """One census tick, back once the checkpoints it started are parked."""
    sampled = supervisor.sample_open_windows()
    supervisor._windows.quiesce()
    return sampled
