"""The guest observer of a retained Kata chat container, and the tool hooks it reads."""

from __future__ import annotations

import json
import logging
import secrets
import subprocess
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container import member_preparation
from cloud_agent_host.container.chat_sandbox_create import ContainerCreationMixin
from cloud_agent_host.container.chat_sandbox_members import MEMBER_REAPER_TARGET, MemberExecMixin
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_NAMESPACE_LABEL,
    CHAT_PROBE_LABEL,
    MEMBER_UID_BASE,
    ChatSandboxSpec,
    claude_member_config_dir,
)
from cloud_agent_host.container.guest_observer_warmup import warm_guest_observer
from cloud_agent_host.container.sandbox import KATA_RUNTIME, SandboxError
from cloud_agent_host.observe import guest_observer, tool_windows
from cloud_agent_host.observe.guest_observer_scripts import WINDOW_DELTA_SCRIPT

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable

    from cloud_agent_host.container.census_channel import CensusChannels
    from cloud_agent_host.container.member_preparation import MemberPreparation
    from cloud_agent_host.observe.guest_observer_locks import (
        GuestObserverLocks,
        GuestObserverState,
    )


#: A warning here is an operator's only record of a partially capable guest.
logger = logging.getLogger("cloud_agent_host.chat_sandbox")

#: A probe older than this was abandoned; the next namespace probe removes it.
PROBE_ABANDONED_AFTER_S = 3600

#: The probe races a guest that has just booted, and a false refusal costs the whole host.
GUEST_OBSERVER_PROBE_ATTEMPTS = 3
#: Lets the observer's first status publication get clear of whatever was still starting.
GUEST_OBSERVER_PROBE_RETRY_S = 2.0
#: A journal slice at its bound, and the publications printed beside it.
OBSERVER_REPLY_MAX_BYTES = guest_observer.MAX_OBSERVATION_BYTES + 64 * 1024


class _ObserverProbeRace(SandboxError):
    """A probe failure that a second attempt may not reproduce.

    Raised only by the stages that read back from a running observer. The other checks are
    properties of the image or kernel, which refuse an incapable host at once.
    """


#: Prints what a process holds: its kernel, user, capabilities and whether it can gain more.
_ISOLATION_REPORT = [
    "python3",
    "-I",
    "-c",
    "import json, os; "
    "s=dict(line.split(':',1) for line in open('/proc/self/status') if ':' in line); "
    "print(json.dumps(dict(kernel=os.uname().release, uid=os.getuid(), "
    "nnp=int(s['NoNewPrivs']), seccomp=int(s['Seccomp']), "
    "effective=int(s['CapEff'],16), permitted=int(s['CapPrm'],16))))",
]


class GuestObserverMixin(ContainerCreationMixin, MemberExecMixin):
    """Probe, run and read a chat's guest observer and tool marks; part of ``ChatSandboxManager``."""

    _guest_observers: GuestObserverLocks
    _census_channels: CensusChannels

    def probe_guest_observer(self) -> str | None:
        """Prove the guest kernel, retained exec isolation and real eBPF delivery.

        The host stops advertising its deployments while a rollout probes it, so a lost race with a
        guest that is still starting must not decide the answer: those stages are retried.
        """
        if self.backend.runtime != KATA_RUNTIME:
            return None
        for attempt in range(1, GUEST_OBSERVER_PROBE_ATTEMPTS):
            try:
                return self._probe_guest_observer_once()
            except _ObserverProbeRace as exc:
                logger.warning(
                    "Kata observer probe lost a race with its own guest; retrying: %s",
                    exc,
                    extra={"event": "guest_observer_probe_retry", "attempt": attempt},
                )
                time.sleep(GUEST_OBSERVER_PROBE_RETRY_S)
        try:
            return self._probe_guest_observer_once()
        except _ObserverProbeRace as exc:
            raise SandboxError(
                f"{exc} (after {GUEST_OBSERVER_PROBE_ATTEMPTS} attempts on a fresh sandbox each time)"
            ) from exc

    def _remove_abandoned_probes(self) -> None:
        """Remove, best effort, this namespace's probes whose process was killed mid-probe."""
        listed = self.exact.run(
            [
                self.backend.docker_binary,
                "container",
                "ls",
                "--all",
                "--no-trunc",
                "--filter",
                f"label={CHAT_PROBE_LABEL}",
                "--format",
                '{"id":{{json .ID}},"namespace":{{json (.Label "'
                + CHAT_NAMESPACE_LABEL
                + '")}},"created":{{json (.Label "'
                + CHAT_PROBE_LABEL
                + '")}}}',
            ],
            timeout=30,
        )
        if listed.returncode != 0:
            return
        abandoned_before = time.time() - PROBE_ABANDONED_AFTER_S
        for line in listed.stdout.splitlines():
            try:
                row = json.loads(line)
                container_id = row["id"]
                if (
                    not isinstance(container_id, str)
                    or not container_id
                    or row["namespace"] != self.backend.sandbox_namespace
                    or int(row["created"]) > abandoned_before
                ):
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            self.exact.run([self.backend.docker_binary, "rm", "--force", container_id], timeout=30)

    def _probe_member_isolation(self, isolation: subprocess.CompletedProcess[bytes]) -> str:
        """Return the probe's guest kernel once member exec proves its isolation."""
        try:
            observed = json.loads(isolation.stdout)
            kernel = observed.pop("kernel", None)
        except (ValueError, TypeError, AttributeError) as exc:
            raise SandboxError("Kata observer probe could not inspect member isolation") from exc
        guest_kernel = self.backend.validate_guest_kernel(kernel)
        if guest_kernel is None:
            raise SandboxError("Kata observer probe returned no guest kernel")
        if (
            isolation.returncode != 0
            or observed
            != {
                "uid": self.backend.uid,
                "nnp": 1,
                "seccomp": 2,
                "effective": 0,
                "permitted": 0,
            }
            or self.backend.uid == 0
        ):
            raise SandboxError("Kata member exec lacks non-root, seccomp or no-new-privileges")
        return guest_kernel

    def _probe_sandbox_user_switch(self, spec: ChatSandboxSpec) -> None:
        """Prove that guest root can give up its privileges, as every cold start's check does.

        Seccomp is not compared: Docker decides it for a privileged exec, not the switch.
        """
        switched = self._kata_privileged_exec(spec, self._as_sandbox_user(_ISOLATION_REPORT))
        try:
            observed = json.loads(switched.stdout)
            held = {name: observed[name] for name in ("uid", "nnp", "effective", "permitted")}
        except (ValueError, TypeError, KeyError) as exc:
            raise SandboxError(
                "Kata guest root could not switch to the sandbox user: " + switched.stderr[:300]
            ) from exc
        expected = {"uid": self.backend.uid, "nnp": 1, "effective": 0, "permitted": 0}
        if switched.returncode != 0 or held != expected:
            raise SandboxError("Kata guest root keeps privileges as the sandbox user")

    def _probe_guest_observer_once(self) -> str:
        """One probe, on a sandbox of its own that is removed however it ends."""
        self._remove_abandoned_probes()
        token = secrets.token_hex(12)
        spec = ChatSandboxSpec(
            thread_id=f"athr_preflight_{token}",
            sandbox_id=f"asbx_preflight_{token}",
            generation=1,
            runtime_id="preflight",
            resident_slot_capacity=2,
            labels={CHAT_PROBE_LABEL: str(int(time.time()))},
        )
        command = self.build_create_command(spec)
        # The production creation and exec flags, without a relay, user state or credential.
        command[command.index("--network") + 1] = "none"
        created = self.exact.run(command, timeout=120)
        if created.returncode != 0:
            raise SandboxError("Kata observer probe creation failed: " + created.stderr[:300])
        try:
            started = self.exact.run(
                [self.backend.docker_binary, "start", spec.container_name], timeout=120
            )
            if started.returncode != 0:
                raise SandboxError("Kata observer probe start failed: " + started.stderr[:300])
            isolation = self.exec_capture(
                spec,
                _ISOLATION_REPORT,
                workdir="/",
                timeout_s=30,
            )
            guest_kernel = self._probe_member_isolation(isolation)
            self._probe_sandbox_user_switch(spec)
            cleanup = self.exec_capture(
                spec,
                ["python3", "-I", MEMBER_REAPER_TARGET, "reap", str(MEMBER_UID_BASE)],
                workdir="/",
                input_bytes=b"",
                user_uid=MEMBER_UID_BASE,
                user_gid=self.backend.gid,
                timeout_s=30,
            )
            if cleanup.returncode != 0:
                raise SandboxError(
                    "Kata member process cleanup self-test failed: "
                    + cleanup.stderr.decode("utf-8", "replace")[:300]
                )
            observer = self._kata_privileged_exec(
                spec, [guest_observer.GUEST_OBSERVER_BINARY, "--self-test"], timeout_s=30
            )
            if observer.returncode != 0:
                raise SandboxError("Kata guest observer self-test failed: " + observer.stderr[:500])
            self._check_observer_self_test(observer.stdout)
            marker = self.exec_capture(
                spec,
                ["/usr/local/libexec/freeinference-tool-mark", "--self-test"],
                workdir="/",
                timeout_s=30,
            )
            if marker.returncode != 0 or marker.stdout.strip() != b"freeinference-tool-mark-v1":
                raise SandboxError("Kata tool marker self-test failed")
            cursor = self.begin_guest_observation(spec, user_uid=self.backend.uid)
            if not cursor.available:
                raise _ObserverProbeRace(
                    "Kata tool marker transport observer is unavailable: "
                    + (cursor.detail or "no detail reported")
                )
            for phase in ("pre", "post"):
                sent = self.exec_capture(
                    spec,
                    [
                        "/usr/local/libexec/freeinference-tool-mark",
                        phase,
                        "/agent-state/tool-marks.log",
                    ],
                    input_bytes=b'{"tool_use_id":"preflight"}',
                    workdir="/",
                    timeout_s=30,
                )
                if sent.returncode != 0:
                    raise SandboxError("Kata tool marker transport helper failed")
            observation = self.finish_guest_observation(spec, cursor)
            delivered = [(mark.phase, mark.tool_use_id) for mark in observation.tool_marks]
            if not observation.complete or delivered != [
                ("pre", "preflight"),
                ("post", "preflight"),
            ]:
                # An incomplete slice could not be read back; a complete one with the wrong marks
                # means that the boundaries never arrived.
                raise _ObserverProbeRace(
                    "Kata observer did not receive trusted tool boundaries: "
                    f"complete={observation.complete} "
                    f"lost_events={observation.lost_events} "
                    f"truncated={observation.truncated} "
                    f"marks={delivered!r} "
                    + (f"detail={observation.detail}" if observation.detail else "")
                )
            return guest_kernel
        finally:
            self.exact.run(
                [self.backend.docker_binary, "rm", "--force", spec.container_name], timeout=30
            )

    def _check_observer_self_test(self, stdout: str) -> None:
        """Accept the helper's identity line and warn of the live counters this guest cannot read.

        A missing counter is not fatal: such a guest still observes process lifecycles.
        """
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        if not lines or not lines[0].startswith("freeinference-guest-observer-v"):
            raise SandboxError("Kata guest observer self-test failed: unrecognised helper identity")
        try:
            capability = json.loads(lines[1]).get("window") or {}
        except (IndexError, ValueError, AttributeError):
            logger.warning(
                "Kata guest observer capability report is unreadable",
                extra={"event": "guest_observer_window_capability_unreadable"},
            )
            return
        missing = [name for name in ("cpu", "storage_io", "pss") if not capability.get(name)]
        if missing:
            logger.warning(
                "Kata guest cannot measure part of a member window: %s",
                ", ".join(missing),
                extra={
                    "event": "guest_observer_window_capability_partial",
                    "missing": missing,
                },
            )

    def member_window_journal_delta(
        self, spec: ChatSandboxSpec, cursor: guest_observer.GuestObserverCursor
    ) -> tuple[bytes, int]:
        """Read the journal bytes this window has not consumed yet, and the offset they end at.

        Fenced by the cursor's device, inode and offset, because a restarted observer would hand
        back another file's bytes under the same path. One read is bounded by
        :data:`~guest_observer.MAX_OBSERVATION_BYTES`; a longer backlog is the next read's.
        """
        if not cursor.available or not cursor.journal_ino:
            return b"", cursor.offset
        result = self.exec_capture(
            spec,
            [
                "python3",
                "-I",
                "-c",
                WINDOW_DELTA_SCRIPT,
                guest_observer.GUEST_OBSERVER_EVENTS,
                str(cursor.offset),
                str(cursor.journal_dev),
                str(cursor.journal_ino),
                str(guest_observer.MAX_OBSERVATION_BYTES),
            ],
            workdir="/",
            timeout_s=10.0,
            user_uid=0,
            user_gid=0,
            max_stdout_bytes=guest_observer.MAX_OBSERVATION_BYTES,
        )
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", "replace")[-300:]
            raise SandboxError(f"member window journal read failed: {detail}")
        return result.stdout, cursor.offset + len(result.stdout)

    def member_window_request(
        self,
        spec: ChatSandboxSpec,
        argv: builtins.list[str],
        *,
        timeout_s: float,
    ) -> subprocess.CompletedProcess[bytes]:
        """Ask the guest observer for one member execution window operation.

        ``argv`` is one of the sampler's fixed verbs, never job input. A census (``sample``, once a
        second for every running member) goes to the container's long-lived ``serve`` helper,
        answered with the exit status an exec would have returned; ``close`` takes an exec of its
        own. A window opens in :meth:`begin_guest_turn`.
        """
        if argv[1:2] == ["sample"]:
            current, _ = self.exact.exec_target(spec)
            status = self._census_channels.request(
                spec.container_name,
                self.build_exec_command(
                    spec,
                    [argv[0], "serve"],
                    workdir="/",
                    interactive=True,
                    user_uid=0,
                    user_gid=0,
                    container_id=current.container_id,
                ),
                argv[1:],
                timeout_s=timeout_s,
                env=self.exec_client_env(),
            )
            return subprocess.CompletedProcess(argv, status, b"", b"")
        return self.exec_capture(
            spec,
            argv,
            workdir="/",
            timeout_s=timeout_s,
            user_uid=0,
            user_gid=0,
        )

    def _guest_observer_controller(
        self, spec: ChatSandboxSpec
    ) -> guest_observer.GuestObserverController:
        """Bind the shared observer contract to this label-verified container."""

        def capture(
            argv: builtins.list[str], timeout_s: float
        ) -> subprocess.CompletedProcess[bytes]:
            return self.exec_capture(
                spec,
                argv,
                workdir="/",
                timeout_s=timeout_s,
                user_uid=0,
                user_gid=0,
                max_stdout_bytes=OBSERVER_REPLY_MAX_BYTES,
            )

        def privileged(
            argv: builtins.list[str], detach: bool, timeout_s: float
        ) -> subprocess.CompletedProcess[str]:
            return self._kata_privileged_exec(spec, argv, detach=detach, timeout_s=timeout_s)

        return guest_observer.GuestObserverController(capture=capture, privileged=privileged)

    def warm_guest_observer(self, spec: ChatSandboxSpec, container_id: str) -> None:
        """Start a just-proven Kata guest's observer before its first prompt needs it."""
        warm_guest_observer(self, spec, container_id)

    def begin_guest_observation(
        self,
        spec: ChatSandboxSpec,
        *,
        user_uid: int,
        measurement_id: str | None = None,
    ) -> guest_observer.GuestObserverCursor:
        """Fence the journal immediately before one member prompt is admitted.

        ``measurement_id`` marks this fence as the start of a member execution window too: the fence
        must come before that window's opening census.
        """
        if self.backend.runtime != KATA_RUNTIME:
            return guest_observer.GuestObserverCursor.unavailable(
                user_uid, "sandbox is not a Kata guest"
            )
        with self._guest_observers.container(spec.container_name) as observers:
            cursor = self._guest_observer_controller(spec).begin(
                user_uid=user_uid, idle=not observers.active, measurement_id=measurement_id
            )
            self._admit_cursor(spec, observers, cursor)
            return cursor

    def _admit_cursor(
        self,
        spec: ChatSandboxSpec,
        observers: GuestObserverState,
        cursor: guest_observer.GuestObserverCursor,
    ) -> None:
        """Record an opened cursor, under the container's observer lock."""
        observers.admit(cursor)
        if observers.active:
            # A census may start this container's channel only while a cursor is open here.
            self._census_channels.open(spec.container_name)

    def begin_guest_turn(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_id: int,
        user_uid: int,
        measurement_id: str,
    ) -> tuple[guest_observer.MemberProcesses, guest_observer.GuestTurnStart]:
        """Take the census, the fence and the member window of one prompt into a Kata guest.

        All in one exec as guest root, in that order
        (:meth:`~guest_observer.GuestObserverController.begin_turn`). The census is what the turn's
        end reaps against, so this raises without one. An observer that cannot answer costs only
        the observation: the census is then taken as outside Kata, with no fence it could trail.
        """
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        # The turn's end reaps with it.
        self.ensure_member_process_reaper(spec)
        try:
            with self._guest_observers.container(spec.container_name) as observers:
                start = self._guest_observer_controller(spec).begin_turn(
                    user_uid=user_uid,
                    idle=not observers.active,
                    measurement_id=measurement_id,
                    parse_processes=self._parse_member_processes,
                )
                self._admit_cursor(spec, observers, start.cursor)
        except guest_observer.MemberCensusError as exc:
            raise SandboxError(f"member process census failed: {exc}") from exc
        processes = start.processes
        if processes is None:
            processes = self.capture_member_processes(
                spec, slot_id=slot_id, user_uid=user_uid, user_gid=self.backend.gid
            )
        return processes, start

    def finish_guest_observation(
        self,
        spec: ChatSandboxSpec,
        cursor: guest_observer.GuestObserverCursor | None,
        *,
        before_release: Callable[[guest_observer.GuestObservation], None] | None = None,
    ) -> guest_observer.GuestObservation:
        """Drain and read exactly one cursor's bounded member event slice.

        ``before_release`` is given the slice while the cursor still keeps the journal from
        rotating, for a caller that has more of it to read.
        """
        try:
            observation = self._guest_observer_controller(spec).finish(cursor)
            if before_release is not None:
                before_release(observation)
            return observation
        finally:
            if cursor is not None:
                with self._guest_observers.container(spec.container_name) as observers:
                    observers.release(cursor)
                    # No open cursor is no open window: a census still queued is then refused rather
                    # than starting a helper that nothing would close.
                    idle = (
                        None
                        if observers.active
                        else self._census_channels.retire(spec.container_name)
                    )
                if idle is not None:
                    idle.close()

    def close_census_channels(self) -> None:
        """End every container's census helper: the manager is stopping."""
        self._census_channels.close_all()

    def tool_mark_reader(self, spec: ChatSandboxSpec) -> tool_windows.ToolMarkReader | None:
        """A bounded reader of the hook marks in a non-Kata container; ``None`` for Kata.

        Kata accepts marks only through the guest-root observer socket: the agent-owned mark file is
        no authority in an untrusted sandbox.
        """
        if self.backend.runtime == KATA_RUNTIME:
            return None
        path = tool_windows.TOOL_MARK_SANDBOX_PATH

        def remote_size() -> int:
            script = (
                "import os, sys\n"
                "try:\n"
                "    size = os.path.getsize(sys.argv[1])\n"
                "except OSError:\n"
                "    size = 0\n"
                "print(size)\n"
            )
            result = self.exec_capture(
                spec,
                ["python3", "-I", "-c", script, path],
                workdir="/",
                timeout_s=5,
                user_uid=self.backend.uid,
                user_gid=self.backend.gid,
            )
            if result.returncode != 0:
                raise SandboxError("tool-mark fence could not be read")
            return int(result.stdout.decode("ascii", "strict").strip() or "0")

        def remote_read(offset: int, count: int) -> bytes:
            bounded = min(max(0, count), tool_windows.MAX_TOOL_MARK_BYTES)
            script = (
                "import os, sys\n"
                "path, offset, count = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])\n"
                "try:\n"
                "    with open(path, 'rb', buffering=0) as handle:\n"
                "        handle.seek(offset)\n"
                "        sys.stdout.buffer.write(handle.read(count))\n"
                "except FileNotFoundError:\n"
                "    pass\n"
            )
            result = self.exec_capture(
                spec,
                ["python3", "-I", "-c", script, path, str(max(0, offset)), str(bounded)],
                workdir="/",
                timeout_s=5,
                user_uid=self.backend.uid,
                user_gid=self.backend.gid,
                max_stdout_bytes=bounded,
            )
            if result.returncode != 0 or len(result.stdout) > bounded:
                raise SandboxError("tool-mark slice could not be read")
            return result.stdout

        return tool_windows.ToolMarkReader(size=remote_size, read=remote_read)

    def install_tool_hooks(
        self,
        spec: ChatSandboxSpec,
        update: dict[str, Any],
        *,
        slot_id: int,
        thread_id: str,
        batch: MemberPreparation | None = None,
    ) -> None:
        """Atomically merge Claude hooks into this member's private settings, inside the container.

        Behind steps already queued on ``batch``, the merge joins their exec, and its failure is
        reported there instead of raised: the hooks are never worth a user's launch.
        """
        uid = MEMBER_UID_BASE + slot_id
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=uid)
        payload = json.dumps(update, separators=(",", ":")).encode()
        if len(payload) > 64 * 1024:
            raise SandboxError("tool hook settings exceed their trusted bound")
        queued = batch is not None and batch.pending
        step = member_preparation.MemberStep(
            (
                "python3",
                "-I",
                "-c",
                member_preparation.TOOL_HOOKS_SCRIPT,
                claude_member_config_dir(slot_id, thread_id),
                tool_windows.TOOL_MARK_SANDBOX_PATH,
            ),
            timeout_s=10,
            failure=lambda stderr: SandboxError(
                "tool hooks could not be installed in retained state: "
                + stderr.decode("utf-8", "replace")[-300:]
            ),
            input_bytes=payload,
            soft="tool hooks not installed" if queued else "",
        )
        member_preparation.run_member_steps(
            self,
            spec,
            step,
            user_uid=uid,
            user_gid=self.backend.gid,
            batch=batch if queued else None,
        )
