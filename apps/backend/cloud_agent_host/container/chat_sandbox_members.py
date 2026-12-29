"""Commands run in a retained chat container as its members, and their processes."""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from cloud_agent_host.bounded_output import (
    OutputPump,
    ReadyThread,
    TextTail,
    protocol_lines,
    text_chunks,
)
from cloud_agent_host.container import chat_sandbox_writers as writers
from cloud_agent_host.container.chat_sandbox_exec import spawn_target
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    CHAT_WORKDIR,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
    SIGN_IN_ENV,
    ChatSandboxSpec,
    MemberProcessReceiptMissing,
)
from cloud_agent_host.container.guest_root_exec import GuestRootExec
from cloud_agent_host.container.process_headroom import (
    SANDBOX_PIDS_LIMIT,
    SandboxFull,
    refused_a_process,
)
from cloud_agent_host.container.sandbox import (
    KATA_RUNTIME,
    ContainerBackend,
    SandboxError,
    SandboxProcess,
)
from cloud_agent_host.member_setup import member_preparation

if TYPE_CHECKING:
    import builtins
    import threading
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.sandbox_commands import SandboxCommands
    from cloud_agent_host.member_setup.member_preparation import MemberPreparation


MEMBER_REAPER_TARGET = "/usr/local/bin/member-process-reaper"


def member_inference_env_path(slot_id: int) -> str:
    """Where one member's owner inference credentials wait for its bash."""
    return f"{MEMBER_TMPFS_ROOT}/{slot_id}/inference-env.sh"


def _cleanup_failure(stderr: bytes) -> SandboxError:
    return SandboxError(
        "member activation process cleanup failed: " + stderr.decode("utf-8", "replace")[:300]
    )


def _reap_step(user_uid: int) -> member_preparation.MemberStep:
    """Reap every process of ``user_uid``."""
    return member_preparation.MemberStep(
        ("python3", "-I", MEMBER_REAPER_TARGET, "reap", str(user_uid)),
        timeout_s=30,
        failure=_cleanup_failure,
        input_bytes=b"",
        reaps=True,
    )


def left_commands_reaper_source() -> str:
    """The guest program that ends a turn or a closed CLI (:mod:`.left_commands_reaper`)."""
    return Path(__file__).with_name("left_commands_reaper.py").read_text(encoding="utf-8")


def _left_commands_step(user_uid: int, request: dict[str, object]) -> member_preparation.MemberStep:
    return member_preparation.MemberStep(
        ("python3", "-I", "-c", left_commands_reaper_source(), str(user_uid)),
        timeout_s=30,
        failure=_cleanup_failure,
        input_bytes=json.dumps(request).encode("ascii"),
    )


def _all_but_sign_in(login_dir: str) -> dict[str, object]:
    """The request that leaves a member only a sign-in for ``login_dir`` in the Terminal."""
    return {"cli_closed": False, "cli_starts": True, "sign_in": f"{SIGN_IN_ENV}={login_dir}"}


class MemberExecMixin(GuestRootExec):
    """Run bounded execs as a chat's members and fence their processes."""

    backend: ContainerBackend
    commands: SandboxCommands

    # For the callers and the parts that still hold the whole manager, until they take the commands
    # themselves.

    @property
    def build_exec_command(self) -> Callable[..., builtins.list[str]]:
        """:meth:`.SandboxCommands.build_exec_command`."""
        return self.commands.build_exec_command

    @property
    def exec_client_env(self) -> Callable[..., dict[str, str]]:
        """:meth:`.SandboxCommands.exec_client_env`."""
        return self.commands.exec_client_env

    @property
    def exec_capture(self) -> Callable[..., subprocess.CompletedProcess[bytes]]:
        """:meth:`.SandboxCommands.exec_capture`."""
        return self.commands.exec_capture

    @property
    def pipe_member_exec(
        self,
    ) -> Callable[
        ..., tuple[subprocess.CompletedProcess[bytes], subprocess.CompletedProcess[bytes]]
    ]:
        """:meth:`.SandboxCommands.pipe_member_exec`."""
        return self.commands.pipe_member_exec

    @property
    def process_count(self) -> Callable[..., int | None]:
        """:meth:`.SandboxCommands.process_count`."""
        return self.commands.process_count

    def spawn(
        self,
        spec: ChatSandboxSpec,
        argv: builtins.list[str],
        *,
        env: dict[str, str] | None = None,
        workdir: str = CHAT_WORKDIR,
        live_input: bool = False,
        user_uid: int | None = None,
        user_gid: int | None = None,
        process_pidfile: str | None = None,
        umask: int = 0o077,
        offline: bool = False,
    ) -> SandboxProcess:
        """Run an attached command inside the retained container.

        ``umask`` is that of a command with a ``process_pidfile``, which itself is always 0600.
        ``offline`` skips the GitHub relay's trust, an exec of its own, for a command that opens no
        connection.
        """
        current, env = spawn_target(self.commands, spec, env, offline=offline)
        exec_argv = argv
        if process_pidfile is not None:
            self._validate_member_pidfile(spec, process_pidfile, user_uid=user_uid)
            # A session leader, so its whole child tree can be interrupted without stopping sibling
            # sessions. The receipt holds the PID and its Linux start time: a stale PID must never
            # signal a later, unrelated process.
            wrapper = (
                'pidfile="$1"; shift; temporary="$pidfile.tmp.$$"; umask 0077; '
                'cleanup() { rm -f -- "$pidfile" "$temporary"; }; '
                "trap cleanup EXIT; "
                "setsid --fork --wait /bin/sh -c '"
                'pidfile="$1"; temporary="$2"; shift 2; '
                'fields=$(sed "s/^[^)]*) //" "/proc/$$/stat") || exit 126; '
                # Read field 22, the start time, in a subshell: ``set --`` here would overwrite the
                # CLI argv that must remain in ``$@``.
                'started=$(set -- $fields; printf "%s" "${20:-}"); '
                'case "$started" in ""|*[!0-9]*) exit 126;; esac; '
                'printf "%s %s\\n" "$$" "$started" > "$temporary" || exit 126; '
                'mv -f -- "$temporary" "$pidfile" || exit 126; '
                f"umask {umask:04o}; "
                'exec "$@"\' sh "$pidfile" "$temporary" "$@"'
            )
            exec_argv = ["/bin/sh", "-c", wrapper, "sh", process_pidfile, *argv]
        command = self.build_exec_command(
            spec,
            exec_argv,
            env=env,
            workdir=workdir,
            interactive=live_input,
            user_uid=user_uid,
            user_gid=user_gid,
            container_id=current.container_id,
        )
        with ReadyThread("retained-sandbox-stderr") as stderr_thread:
            process = subprocess.Popen(
                command,
                env=self.exec_client_env(env),
                stdin=subprocess.PIPE if live_input else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            return _RetainedExecProcess(
                process,
                manager=self,
                spec=spec,
                process_pidfile=process_pidfile,
                user_uid=user_uid,
                user_gid=user_gid,
                stderr_thread=stderr_thread,
            )

    def _validate_member_pidfile(
        self,
        spec: ChatSandboxSpec,
        pidfile: str,
        *,
        user_uid: int | None,
    ) -> int:
        """Validate one member resident or bounded retained-command PID path."""
        command_match = re.fullmatch(
            rf"{re.escape(ACTIVATION_TMPFS)}/command-[0-9a-f]{{32}}\.pid",
            pidfile,
        )
        if command_match is not None:
            if user_uid != self.backend.uid:
                raise ValueError("command PID file does not match the sandbox uid")
            return -1
        member_match = re.fullmatch(
            rf"{re.escape(MEMBER_TMPFS_ROOT)}/([0-9]+)/resident-[0-9a-f]{{32}}\.pid",
            pidfile,
        )
        if member_match is None:
            raise ValueError("process-scoped kill requires a shared member PID file")
        slot_id = int(member_match.group(1))
        if slot_id >= spec.resident_slot_capacity:
            raise ValueError("resident PID file is outside sandbox capacity")
        if user_uid != MEMBER_UID_BASE + slot_id:
            raise ValueError("resident PID file does not match its member uid")
        return slot_id

    def write_member_inference_env(
        self,
        spec: ChatSandboxSpec,
        script: str,
        *,
        slot_id: int,
        user_uid: int,
        user_gid: int,
    ) -> str:
        """Write one member's ``BASH_ENV`` script of owner inference credentials; return its path.

        The member tmpfs is private to that uid; the values travel over stdin, never argv.
        """
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        path = member_inference_env_path(slot_id)
        write_script = (
            'set -eu; target="$1"; temporary="$target.tmp.$$"; umask 077; '
            "trap 'rm -f -- \"$temporary\"' EXIT HUP INT TERM; "
            'cat > "$temporary"; mv "$temporary" "$target"; '
            "trap - EXIT HUP INT TERM"
        )
        result = self.exec_capture(
            spec,
            ["/bin/sh", "-c", write_script, "sh", path],
            workdir="/",
            timeout_s=20,
            input_bytes=script.encode("utf-8"),
            user_uid=user_uid,
            user_gid=user_gid,
        )
        if result.returncode != 0:
            raise SandboxError(
                "member inference environment could not be written: "
                + result.stderr.decode("utf-8", "replace")[:300]
            )
        return path

    def ensure_member_process_reaper(self, spec: ChatSandboxSpec) -> None:
        """Refuse a container without the image's root-owned reaper; probed once per container."""
        proven = self.exact.proven.get(spec)
        if self.exact.proven.holds_helper(proven, MEMBER_REAPER_TARGET):
            return
        probe = self.exec_capture(
            spec,
            [
                "/bin/sh",
                "-c",
                'test "$(stat -c %u:%g:%a "$1" 2>/dev/null)" = 0:0:555',
                "sh",
                MEMBER_REAPER_TARGET,
            ],
            workdir="/",
            timeout_s=20,
            user_uid=0,
            user_gid=0,
        )
        if probe.returncode != 0:
            raise SandboxError(
                f"chat sandbox has no root-owned member-process-reaper at {MEMBER_REAPER_TARGET}"
            )
        self.exact.proven.note_helper(proven, MEMBER_REAPER_TARGET)

    def reap_member_processes(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_id: int,
        user_uid: int,
        user_gid: int,
        login_dir: str,
        batch: MemberPreparation | None = None,
        sign_in_open: bool = False,
    ) -> None:
        """Kill unattached live CLI trees in exactly one private member slot.

        With ``sign_in_open`` a sign-in for ``login_dir`` in the Terminal stays. One for a chat
        that held the slot before ends either way.

        Also drops what an earlier launch in the slot left: its owner inference credentials, and
        every vendor login but ``login_dir``, the launching chat's own. A slot freed by a deleted
        chat may next run another's member under the same UID, which must not find them. Runs in one
        exec, or queued on ``batch``.
        """
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        if not re.fullmatch(
            rf"{re.escape(MEMBER_TMPFS_ROOT)}/{slot_id}/logins/[0-9a-f]{{64}}", login_dir
        ):
            raise ValueError("the kept login is not one of this slot's")
        stale = member_preparation.MemberStep(
            (
                "/bin/sh",
                "-c",
                "set -eu; "
                f"rm -f -- {MEMBER_TMPFS_ROOT}/{slot_id}/resident-*.pid "
                f"{member_inference_env_path(slot_id)}; "
                'logins="${1%/*}"; '
                'if test -L "$logins"; then rm -f -- "$logins"; fi; '
                'if test -d "$logins"; then '
                'find "$logins" -mindepth 1 -maxdepth 1 ! -name "${1##*/}" -exec rm -rf -- {} +; '
                "fi",
                "sh",
                login_dir,
            ),
            timeout_s=20,
            failure=lambda stderr: SandboxError(
                "stale resident process cleanup failed: " + stderr.decode("utf-8", "replace")[:300]
            ),
        )
        member_preparation.run_member_steps(
            self,
            spec,
            _left_commands_step(
                user_uid,
                _all_but_sign_in(login_dir),
            )
            if sign_in_open
            else _reap_step(user_uid),
            stale,
            user_uid=user_uid,
            user_gid=user_gid,
            batch=batch,
        )

    def capture_member_processes(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_id: int,
        user_uid: int,
        user_gid: int,
    ) -> tuple[tuple[int, int], ...]:
        """Capture the resident PID/start-time set before one turn."""
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        self.ensure_member_process_reaper(spec)
        result = self.exec_capture(
            spec,
            ["python3", "-I", MEMBER_REAPER_TARGET, "capture", str(user_uid)],
            workdir="/",
            timeout_s=20,
            user_uid=user_uid,
            user_gid=user_gid,
        )
        if result.returncode != 0:
            raise SandboxError(
                "member process census failed: " + result.stderr.decode("utf-8", "replace")[:300]
            )
        return self._parse_member_processes(result.stdout)

    def await_member_launch(
        self,
        spec: ChatSandboxSpec,
        *,
        pidfile: str,
        launcher: str,
        user_uid: int,
        user_gid: int,
    ) -> None:
        """Return once the process ``pidfile`` names has stopped being ``launcher``.

        The launcher forks the member's request meter, waits until it serves, then becomes the CLI.
        A process census taken earlier would miss the meter, and the turn's reap would kill it.
        """
        self._validate_member_pidfile(spec, pidfile, user_uid=user_uid)
        result = self.exec_capture(
            spec,
            ["/bin/sh", "-c", _AWAIT_LAUNCH_SCRIPT, "sh", pidfile, launcher],
            workdir="/",
            timeout_s=_AWAIT_LAUNCH_TIMEOUT_S + 5,
            user_uid=user_uid,
            user_gid=user_gid,
        )
        if result.returncode != 0:
            raise SandboxError(
                f"member CLI launch did not finish (exit {result.returncode}): "
                + result.stderr.decode("utf-8", "replace")[:300]
            )

    def reap_member_processes_except(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_id: int,
        user_uid: int,
        user_gid: int,
        baseline: tuple[tuple[int, int], ...],
        resident: tuple[tuple[int, int], ...] | None,
    ) -> None:
        """Reap every member process not present in a fenced baseline.

        A sign-in in one of the member's terminals stays whenever it was opened. ``resident`` is
        the census from before the CLI's first prompt, ``None`` if this turn's is the first; what
        it names is no sign-in (:mod:`.left_commands_reaper`).

        Runs as the member UID (the container has no CAP_KILL), validates start times against PID
        reuse, and repeats through SIGKILL so a process cannot escape by forking during cleanup.
        """
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        request: dict[str, object] = {
            "cli_closed": False,
            "resident": self._canonical_member_processes(
                baseline if resident is None else resident
            ),
            "baseline": self._canonical_member_processes(baseline),
            "leaves_commands": False,
        }
        step = _left_commands_step(user_uid, request)
        member_preparation.run_member_steps(self, spec, step, user_uid=user_uid, user_gid=user_gid)

    def reap_member_processes_leaving_commands(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_id: int,
        user_uid: int,
        user_gid: int,
        resident: tuple[tuple[int, int], ...],
        baseline: tuple[tuple[int, int], ...],
        started_too: bool,
    ) -> None:
        """Reap as :meth:`reap_member_processes_except`, but leave the CLI's background commands.

        ``resident`` is the census from before the CLI's first prompt, so it names the CLI and no
        process of the agent's. Without ``started_too`` only commands that ``baseline``, the census
        from before this turn, already names are left (:mod:`.left_commands_reaper`). A sign-in in
        one of the member's terminals stays whenever it was opened.
        """
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        request: dict[str, object] = {
            "cli_closed": False,
            "resident": self._canonical_member_processes(resident),
            "baseline": self._canonical_member_processes(baseline),
            "leaves_commands": True,
            "started_too": started_too,
        }
        step = _left_commands_step(user_uid, request)
        member_preparation.run_member_steps(self, spec, step, user_uid=user_uid, user_gid=user_gid)

    def reap_after_member_cli(
        self, spec: ChatSandboxSpec, *, slot_id: int, user_uid: int, user_gid: int
    ) -> None:
        """End what a member's closed CLI left running, such as its background commands.

        Each command leads a session of its own, so the CLI's kill, which goes to its process
        group, misses it. What the host itself runs as the member stays, a newer CLI included.
        """
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        step = _left_commands_step(user_uid, {"cli_closed": True})
        member_preparation.run_member_steps(self, spec, step, user_uid=user_uid, user_gid=user_gid)

    def reap_lost_member(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_id: int,
        user_uid: int,
        user_gid: int,
        login_dir: str,
        only_look: bool = False,
    ) -> None:
        """End every process of a member whose session is lost, but a sign-in for ``login_dir``.

        With ``only_look`` it ends none, and raises if there is one.

        That includes a CLI that outlived its close or its sandbox manager. It looks like any other
        exec of the host's, so :meth:`reap_after_member_cli` would leave it. The caller makes sure
        that no chat still runs in the slot.
        """
        self._validate_member_identity(spec, slot_id=slot_id, user_uid=user_uid)
        step = _left_commands_step(
            user_uid, {**_all_but_sign_in(login_dir), "only_look": only_look}
        )
        member_preparation.run_member_steps(self, spec, step, user_uid=user_uid, user_gid=user_gid)

    @staticmethod
    def _validate_member_identity(
        spec: ChatSandboxSpec,
        *,
        slot_id: int,
        user_uid: int,
    ) -> None:
        if not 0 <= slot_id < spec.resident_slot_capacity:
            raise ValueError("resident slot is outside this shared sandbox")
        if user_uid != MEMBER_UID_BASE + slot_id:
            raise ValueError("resident slot does not match its member uid")

    @staticmethod
    def _parse_member_processes(payload: bytes) -> tuple[tuple[int, int], ...]:
        try:
            text = payload.decode("ascii")
        except UnicodeDecodeError as exc:
            raise SandboxError("member process census is not ASCII") from exc
        found: builtins.list[tuple[int, int]] = []
        seen: set[int] = set()
        for line in text.splitlines():
            fields = line.split()
            if len(fields) != 2 or any(
                not field.isascii() or not field.isdigit() for field in fields
            ):
                raise SandboxError("member process census is malformed")
            pid, started = (int(field) for field in fields)
            if pid <= 1 or started <= 0 or pid in seen or len(found) >= 4096:
                raise SandboxError("member process census is outside its identity fence")
            seen.add(pid)
            found.append((pid, started))
        return tuple(sorted(found))

    @staticmethod
    def _canonical_member_processes(
        processes: tuple[tuple[int, int], ...],
    ) -> tuple[tuple[int, int], ...]:
        return MemberExecMixin._parse_member_processes(
            "".join(f"{pid} {started}\n" for pid, started in processes).encode("ascii")
        )

    def operation_writer_uids(self, spec: ChatSandboxSpec) -> builtins.list[int]:
        """Enumerate active operation identities (:func:`writers.operation_writer_uids`)."""
        return writers.operation_writer_uids(self, spec)

    def freeze_shared_writers(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_ids: builtins.list[int],
        token: str,
        expected_container_id: str | None = None,
    ) -> str:
        """Stop every shared-workspace writer for one short capture (:func:`writers.freeze`)."""
        return writers.freeze(
            self,
            spec,
            slot_ids=slot_ids,
            token=token,
            expected_container_id=expected_container_id,
        )

    def thaw_shared_writers(
        self,
        spec: ChatSandboxSpec,
        *,
        slot_ids: builtins.list[int],
        manifest: str,
        require_exact_census: bool = True,
        expected_container_id: str | None = None,
        until: float | None = None,
    ) -> None:
        """Resume exactly the frozen processes (:func:`writers.thaw`)."""
        writers.thaw(
            self,
            spec,
            slot_ids=slot_ids,
            manifest=manifest,
            require_exact_census=require_exact_census,
            expected_container_id=expected_container_id,
            until=until,
        )

    def kill_member_process(
        self,
        spec: ChatSandboxSpec,
        *,
        pidfile: str,
        user_uid: int,
        user_gid: int,
    ) -> None:
        """Signal one verified resident or command process group, never the container."""
        self._validate_member_pidfile(spec, pidfile, user_uid=user_uid)
        argv = ["/bin/sh", "-c", _MEMBER_REAPER_SCRIPT, "sh", str(user_uid), pidfile]
        result = (
            self._kata_privileged_exec(spec, argv, timeout_s=20)
            if self.backend.runtime == KATA_RUNTIME
            else self.exec_capture(
                spec,
                argv,
                workdir="/",
                timeout_s=20,
                user_uid=user_uid,
                user_gid=user_gid,
            )
        )
        if result.returncode != 0:
            stderr = (
                result.stderr.decode("utf-8", "replace")
                if isinstance(result.stderr, bytes)
                else str(result.stderr or "")
            )
            if isinstance(result.stdout, bytes) and refused_a_process(result):
                raise SandboxFull("resident process cleanup found no process left in the sandbox")
            raise _member_kill_failure(result.returncode, stderr)


#: How long a launcher may take to start its meter and become the CLI.
_AWAIT_LAUNCH_TIMEOUT_S = 15
#: ``$1`` the receipt, ``$2`` the launcher's path. Exit 125: no receipt in time; 126: the process
#: ended, or its PID now names another; 124: the launcher never became the CLI. An exiting process
#: has an empty command line before it turns Z, so only a non-empty one that is not the launcher's
#: is the CLI.
_AWAIT_LAUNCH_SCRIPT = (
    'set -u; pidfile="$1"; launcher="$2"; attempt=0; '
    f"limit={_AWAIT_LAUNCH_TIMEOUT_S * 50}; "
    "while :; do "
    'receipt=$(cat -- "$pidfile" 2>/dev/null || :); set -- $receipt; '
    '[ "$#" -eq 2 ] && break; '
    'attempt=$((attempt + 1)); [ "$attempt" -lt "$limit" ] || exit 125; sleep 0.02; done; '
    'pid="$1"; started="$2"; '
    "while :; do "
    'fields=$(sed "s/^[^)]*) //" "/proc/$pid/stat" 2>/dev/null) || exit 126; '
    "set -- $fields; "
    'case "${1:-}" in Z|X) exit 126;; esac; [ "${20:-}" = "$started" ] || exit 126; '
    'argv=$(tr "\\000" "\\n" < "/proc/$pid/cmdline" 2>/dev/null) || exit 126; '
    'if [ -n "$argv" ]; then printf "%s\\n" "$argv" | grep -qxF -- "$launcher" || exit 0; fi; '
    'attempt=$((attempt + 1)); [ "$attempt" -lt "$limit" ] || exit 124; sleep 0.02; done'
)
#: The member reaper's exit when no process receipt appeared in its wait.
_REAPER_NO_RECEIPT = 125
#: The reaper may start a process to wait with while the sandbox has fewer threads than this.
_REAPER_SLEEPS_BELOW = SANDBOX_PIDS_LIMIT - 128
#: Wait for one PID/start receipt, verify it, and kill its process group. Once there is a receipt,
#: only builtins run until the group has ended: in a sandbox at its limit of processes the shell can
#: start none. ``sleep`` is the exception, while the sandbox has room for one.
_MEMBER_REAPER_SCRIPT = (
    'set -eu; expected_uid="$1"; pidfile="$2"; '
    # In hundredths of a second.
    'read_clock() { read -r clock rest < /proc/uptime; clock="${clock%.*}${clock#*.}"; }; '
    # kill -0 sees zombies too, and a delayed reap is not a surviving command, so look at each
    # process's state.
    'group_alive() { kill -0 "-$pid" 2>/dev/null || return 1; alive=1; threads=0; '
    "for task in /proc/[0-9]*/stat; do "
    '{ read -r raw < "$task"; } 2>/dev/null || continue; '
    'set -- ${raw##*) }; threads="$((threads + ${18:-1}))"; '
    '[ "${3:-}" = "$pid" ] || continue; '
    'case "${1:-}" in Z|X) continue;; esac; alive=0; '
    'done; return "$alive"; }; '
    'ends_within() { read_clock; until="$((clock + $1))"; '
    'while group_alive; do read_clock; [ "$clock" -lt "$until" ] || return 1; '
    f'[ "$threads" -ge {_REAPER_SLEEPS_BELOW} ] || sleep 0.05; done; }}; '
    "attempt=0; ready=0; "
    'while [ "$attempt" -lt 40 ]; do '
    'pid=""; started=""; { read -r pid started < "$pidfile"; } 2>/dev/null || :; '
    'case "$pid" in ""|*[!0-9]*) ;; *) case "$started" in '
    '""|*[!0-9]*) ;; *) ready=1; break;; esac;; esac; '
    "attempt=$((attempt + 1)); sleep 0.05; done; "
    f'[ "$ready" = 1 ] || exit {_REAPER_NO_RECEIPT}; '
    'owner=""; { while read -r key real owner rest; do [ "$key" != Uid: ] || break; owner=""; '
    'done < "/proc/$pid/status"; } 2>/dev/null || :; '
    '[ "$owner" = "$expected_uid" ] || exec rm -f -- "$pidfile"; '
    'raw=""; { read -r raw < "/proc/$pid/stat"; } 2>/dev/null || :; '
    "set -- ${raw##*) }; current_pgid=${3:-}; current_started=${20:-}; "
    '[ "$current_pgid" = "$pid" ] && [ "$current_started" = "$started" ] '
    '|| { rm -f -- "$pidfile"; exit 126; }; '
    'kill -TERM "-$pid" 2>/dev/null || :; '
    'ends_within 200 || { kill -KILL "-$pid" 2>/dev/null || :; ends_within 500 || exit 124; }; '
    'exec rm -f -- "$pidfile"'
)

#: How long a killed command whose receipt is gone may take to finish exiting.
_RECEIPT_EXIT_GRACE_S = 5.0


def _member_kill_failure(returncode: int, stderr: str) -> SandboxError:
    """Name a failed member reaper run.

    Only the reaper's own silent exit means a missing receipt: a Docker failure that shares the code
    explains itself on stderr.
    """
    if returncode == _REAPER_NO_RECEIPT and not stderr.strip():
        return MemberProcessReceiptMissing("resident process receipt is missing")
    return SandboxError("resident process cleanup failed: " + stderr[:300])


class _RetainedExecProcess(SandboxProcess):
    """An attached ``docker exec`` with member-scoped cleanup."""

    def __init__(
        self,
        process: subprocess.Popen[str],
        *,
        manager: MemberExecMixin,
        spec: ChatSandboxSpec,
        process_pidfile: str | None,
        user_uid: int | None,
        user_gid: int | None,
        stderr_thread: ReadyThread | None = None,
    ) -> None:
        self._process = process
        self._manager = manager
        self._spec = spec
        self._process_pidfile = process_pidfile
        self._user_uid = user_uid
        self._user_gid = user_gid
        self._stderr_tail = TextTail()
        self._stderr_thread: threading.Thread | None = None
        if process.stderr is not None:
            self._stderr_thread = (stderr_thread or ReadyThread("retained-sandbox-stderr")).give(
                self._drain_stderr
            )

    def _drain_stderr(self) -> None:
        assert self._process.stderr is not None
        for chunk in text_chunks(self._process.stderr):
            self._stderr_tail.append(self.sieve_stderr(chunk))

    def lines(self) -> Iterator[str]:
        try:
            yield from protocol_lines(self.chunks(), shorten=self.shorten_line)
        except SandboxError:
            # Docker's attached exec channels can backpressure cleanup execs, so discard the
            # remaining stdout while the scoped reaper runs.
            with contextlib.suppress(Exception):
                drain = OutputPump(self.chunks(), name="oversized-resident-output")
                drain.close(drain=True)
            self.kill()
            raise

    def chunks(self) -> Iterator[str]:
        assert self._process.stdout is not None
        yield from text_chunks(self._process.stdout)

    def byte_chunks(self) -> Iterator[bytes]:
        yield from self._pipe_bytes(self._process.stdout)

    def write_line(self, text: str) -> None:
        if self._process.stdin is None:
            raise SandboxError("this retained exec was not spawned with live input")
        self._process.stdin.write(text.rstrip("\n") + "\n")
        self._process.stdin.flush()

    def close_stdin(self) -> None:
        if self._process.stdin is not None:
            with contextlib.suppress(OSError):
                self._process.stdin.close()

    def poll(self) -> int | None:
        return self._process.poll()

    def kill(self) -> None:
        """Kill only this verified exec process group, never its container."""
        try:
            if self._process_pidfile is None:
                raise SandboxError("retained exec has no process-scoped kill receipt")
            assert self._user_uid is not None and self._user_gid is not None
            try:
                self._manager.kill_member_process(
                    self._spec,
                    pidfile=self._process_pidfile,
                    user_uid=self._user_uid,
                    user_gid=self._user_gid,
                )
            except (MemberProcessReceiptMissing, SandboxFull):
                # A resident CLI exits on its own after stdin EOF, and its launcher then deletes the
                # receipt. An exec that still runs after that remains a failed kill.
                if not self._exits_within(_RECEIPT_EXIT_GRACE_S):
                    raise
        finally:
            if self._process.poll() is None:
                self._process.kill()

    def _exits_within(self, seconds: float) -> bool:
        try:
            self._process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            return False
        return True

    def wait(self) -> int:
        return self._process.wait()

    def stderr_text(self) -> str:
        # A live CLI holds stderr open for its whole life; the tail so far is the answer until then.
        if self._stderr_thread is not None and self._process.poll() is not None:
            self._stderr_thread.join(timeout=5)
        return self._stderr_tail.text()
