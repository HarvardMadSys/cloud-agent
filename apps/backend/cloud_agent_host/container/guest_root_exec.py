"""The sandbox manager's own Kata guest-root exec.

Kept off :class:`~cloud_agent_host.container.exact_container.ExactContainer`, which every module
that reaches a chat's container is handed. The group network's one use of it is writing the guest's
network files: :meth:`GuestRootExec.sync_guest_network` takes no argv, and
:meth:`GuestRootExec.sync_guest_network_then` runs the one it takes as the sandbox user.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from cloud_agent_host.bounded_output import capture_bounded
from cloud_agent_host.container.chat_sandbox_models import GUEST_OBSERVER_ROOT
from cloud_agent_host.container.sandbox import KATA_RUNTIME, SandboxError

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import (
        ChatSandboxInspection,
        ChatSandboxSpec,
    )
    from cloud_agent_host.container.exact_container import ExactContainer

#: The relay block's first and last lines in ``/etc/hosts``, by which every reader finds it.
RELAY_BLOCK_BEGIN = "# BEGIN FREEINFERENCE RELAYS\n"
RELAY_BLOCK_END = "# END FREEINFERENCE RELAYS\n"

#: Writes the relay block and the one resolver, each file only while root-owned and protected.
#: Rewrites take turns by a lock on a directory only guest root can open, held until the script's
#: process ends. Never lock the two files themselves: every sandbox process can read them, which is
#: enough to hold a lock on them, and each activation of the group would wait for it.
_GUEST_NETWORK_SCRIPT = (
    "import fcntl, ipaddress, json, os, stat, sys\n"
    "entries=json.loads(sys.argv[1])\n"
    "resolver=str(ipaddress.IPv4Address(sys.argv[2]))\n"
    "def protected(f, name):\n"
    " s=os.fstat(f.fileno())\n"
    " if not stat.S_ISREG(s.st_mode) or s.st_uid != 0 or s.st_mode & 0o022:\n"
    "  raise RuntimeError('guest '+name+' is not root-owned and protected')\n"
    f"begin={RELAY_BLOCK_BEGIN!r}\n"
    f"end={RELAY_BLOCK_END!r}\n"
    f"lock=os.open({GUEST_OBSERVER_ROOT!r}, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)\n"
    "fcntl.flock(lock, fcntl.LOCK_EX)\n"
    "fd=os.open('/etc/hosts', os.O_RDWR | os.O_NOFOLLOW)\n"
    "with os.fdopen(fd, 'r+') as f:\n"
    " protected(f, 'hosts file')\n"
    " original=f.read(65537)\n"
    " text=original\n"
    " if len(text)>65536: raise RuntimeError('guest hosts file is too large')\n"
    " if begin in text:\n"
    "  before, rest=text.split(begin,1)\n"
    "  if end not in rest: raise RuntimeError('invalid managed relay block')\n"
    "  text=before+rest.split(end,1)[1]\n"
    " text=text.rstrip()+'\\n'+begin\n"
    " text+=''.join(ip+' '+host+'\\n' for host,ip in sorted(entries.items()))\n"
    " if original != text+end:\n"
    "  f.seek(0); f.write(text+end); f.truncate()\n"
    "fd=os.open('/etc/resolv.conf', os.O_RDWR | os.O_NOFOLLOW)\n"
    "with os.fdopen(fd, 'r+') as f:\n"
    " protected(f, 'resolv.conf')\n"
    " desired='nameserver '+resolver+'\\n'\n"
    " if f.read(len(desired)+1) != desired:\n"
    "  f.seek(0); f.write(desired); f.truncate()\n"
)

#: The comment line a marked rewrite adds to both files, followed by 32 lowercase hex digits.
SYNC_MARK_PREFIX = "# sync "


def _with_sync_mark(script: str) -> str:
    """``script``, writing the mark its third argument carries into both files.

    Run only with ``kata_guest_network_resync_s`` above 0: a fresh mark read back from the host's
    copy of both files proves that this guest's writes reach them
    (:mod:`cloud_agent_host.network.guest_network_resync`).
    """
    for old, new in (
        (
            "resolver=str(ipaddress.IPv4Address(sys.argv[2]))\n",
            "resolver=str(ipaddress.IPv4Address(sys.argv[2]))\n"
            "mark=sys.argv[3]\n"
            "if len(mark) != 32 or not set(mark) <= set('0123456789abcdef'):\n"
            " raise RuntimeError('invalid sync mark')\n"
            f"marked={SYNC_MARK_PREFIX!r}+mark+'\\n'\n",
        ),
        (" text+=''.join(", " text+=marked+''.join("),
        (
            " desired='nameserver '+resolver+'\\n'\n",
            " desired='nameserver '+resolver+'\\n'+marked\n",
        ),
    ):
        if script.count(old) != 1:
            raise RuntimeError(f"the guest network script no longer holds {old!r} once")
        script = script.replace(old, new)
    return script


_MARKED_GUEST_NETWORK_SCRIPT = _with_sync_mark(_GUEST_NETWORK_SCRIPT)

#: The exit code of :meth:`GuestRootExec.sync_guest_network_then` when the files were not written.
GUEST_SYNC_FAILED = 97
#: Writes the files with the script and arguments given first, then becomes the rest of its
#: arguments. Nothing of the rest runs when the write fails.
_SYNC_THEN = (
    f'python3 -I -c "$1" "$2" "$3" || exit {GUEST_SYNC_FAILED}; shift 3; exec "$@" </dev/null'
)
#: What one combined exec holds of each output stream.
_OUTPUT_LIMIT_BYTES = 1024 * 1024

_NOT_RUNNING = "chat sandbox must be started before guest observation"


class GuestRootExec:
    """Run source-controlled platform helpers as Kata guest root, for the sandbox manager only."""

    exact: ExactContainer

    def _kata_privileged_exec(
        self,
        spec: ChatSandboxSpec,
        argv: list[str],
        *,
        detach: bool = False,
        timeout_s: float = 30,
    ) -> subprocess.CompletedProcess[str]:
        """Run one source-controlled platform helper as Kata guest root.

        Not a general privileged-exec API: callers pass only fixed argv, and the runtime guard keeps
        them from gaining privilege on the host's shared kernel under runc.
        """
        command, proven = self._guest_root_command(spec, argv, detach=detach)
        result = self.exact.run(command, timeout=timeout_s)
        return self.exact.checked_exec(spec, proven, result, not_running=_NOT_RUNNING)

    def _guest_root_command(
        self, spec: ChatSandboxSpec, argv: list[str], *, detach: bool = False
    ) -> tuple[list[str], ChatSandboxInspection | None]:
        """The guest-root ``docker exec`` of ``argv``, and the proven container it enters, if any."""
        exact = self.exact
        if exact.backend.runtime != KATA_RUNTIME:
            raise SandboxError("guest-root platform helpers require the Kata runtime")
        current, proven = exact.exec_target(spec, not_running=None)
        if current.sandbox_runtime != KATA_RUNTIME:
            raise SandboxError("guest-root platform helpers require an inspected Kata container")
        if proven is None and not current.running:
            raise SandboxError(_NOT_RUNNING)
        command = [exact.backend.docker_binary, "exec"]
        if detach:
            command.append("--detach")
        command += [
            "--privileged",
            "--user",
            "0:0",
            "--workdir",
            "/",
            current.container_id,
            *argv,
        ]
        return command, proven

    def sync_guest_network(
        self,
        spec: ChatSandboxSpec,
        addresses: dict[str, str],
        resolver: str,
        *,
        mark: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Write the guest's relay hosts and its one resolver, with ``mark`` in both files if given."""
        script = _GUEST_NETWORK_SCRIPT if mark is None else _MARKED_GUEST_NETWORK_SCRIPT
        argv = ["python3", "-I", "-c", script, json.dumps(addresses), resolver]
        if mark is not None:
            argv.append(mark)
        return self._kata_privileged_exec(spec, argv)

    def _as_sandbox_user(self, argv: list[str]) -> list[str]:
        """``argv`` as guest root starts it to run as the sandbox user, for good.

        The probe before a host takes work proves this switch on the host's own kernel and image.
        """
        backend = self.exact.backend
        return [
            "/usr/bin/setpriv",
            f"--reuid={backend.uid}",
            f"--regid={backend.gid}",
            *("--clear-groups", "--no-new-privs", "--"),
            *argv,
        ]

    def sync_guest_network_then(
        self,
        spec: ChatSandboxSpec,
        addresses: dict[str, str],
        resolver: str,
        argv: list[str],
        *,
        timeout_s: float,
    ) -> subprocess.CompletedProcess[bytes]:
        """Do :meth:`sync_guest_network`, then run ``argv`` as the sandbox user, in one exec.

        ``argv`` runs only after both files are written, without root, its capabilities or a way to
        regain them, as :meth:`SandboxCommands.build_exec_command` would run it. A failed write
        exits with :data:`GUEST_SYNC_FAILED`.
        """
        command, proven = self._guest_root_command(
            spec,
            [
                *("/bin/sh", "-c", _SYNC_THEN, "sh"),
                *(_GUEST_NETWORK_SCRIPT, json.dumps(addresses), resolver),
                *self._as_sandbox_user(argv),
            ],
        )
        try:
            result = capture_bounded(
                command,
                # Inherited, as the Docker CLI needs its own configuration.
                env=None,
                timeout=timeout_s,
                max_stdout_bytes=_OUTPUT_LIMIT_BYTES,
                max_stderr_bytes=_OUTPUT_LIMIT_BYTES,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError(f"chat sandbox exec failed: {exc}") from exc
        return self.exact.checked_exec(spec, proven, result, not_running=_NOT_RUNNING)
