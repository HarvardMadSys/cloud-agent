"""Commands run in the exact container of a retained chat.

:class:`SandboxCommands` composes the ``docker exec`` commands and runs the ones that end by
themselves. The other parts of the sandbox and the installers run theirs through it, and it holds
the one :class:`~cloud_agent_host.container.exact_container.ExactContainer` that they all share.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import time
from functools import partial
from typing import TYPE_CHECKING

from cloud_agent_host.bounded_output import begins_output, capture_bounded, stderr_tails
from cloud_agent_host.container.chat_sandbox_models import CHAT_WORKDIR
from cloud_agent_host.container.exec_input import rest_of_file, with_counted_input
from cloud_agent_host.container.process_headroom import ProcessHeadroom, refused_a_process
from cloud_agent_host.container.sandbox import KATA_RUNTIME, SandboxError
from cloud_agent_shared.environment import (
    DOCKER_CLIENT_ENV as _DOCKER_CLIENT_ENV,
    DOCKER_CLIENT_PREFIXES as _DOCKER_CLIENT_ENV_PREFIXES,
    PROXY_ENV,
)
from cloud_agent_shared.operation_profiling import StageObserver, substage

if TYPE_CHECKING:
    from typing import BinaryIO

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.exact_container import ExactContainer


#: What one bounded exec holds of each output stream unless its caller asks for more stdout.
EXEC_CAPTURE_LIMIT_BYTES = 1024 * 1024
_UNPRIVILEGED_EXEC = ("/usr/bin/setpriv", "--no-new-privs", "--")
# A sandbox environment reaches ``docker exec`` by name (``--env KEY``), its value through the
# Docker CLI's own environment, so a credential never sits in the client's argv. Only the names the
# Docker CLI itself reads travel as ``KEY=VALUE``: a sandbox value under one of them must not
# reconfigure the client, and none carries a secret.
_PROXY_ENV = frozenset(name.upper() for name in PROXY_ENV)


def _exec_env_by_name(key: str) -> bool:
    """Whether one sandbox variable crosses ``docker exec`` as a bare name."""
    return not (
        key in _DOCKER_CLIENT_ENV
        or key.upper() in _PROXY_ENV
        or key.startswith(_DOCKER_CLIENT_ENV_PREFIXES)
    )


class SandboxCommands:
    """Compose and run commands in a chat's container, as any of its users."""

    def __init__(self, exact: ExactContainer) -> None:
        self.exact = exact
        self.backend = exact.backend
        #: Room for these commands in a full sandbox; the container's start sets its limit back.
        self.headroom = ProcessHeadroom(exact)

    def build_exec_command(
        self,
        spec: ChatSandboxSpec,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        workdir: str = CHAT_WORKDIR,
        interactive: bool = False,
        tty: bool = False,
        user_uid: int | None = None,
        user_gid: int | None = None,
        container_id: str | None = None,
    ) -> list[str]:
        """Compose ``docker exec``; run it with the environment :meth:`exec_client_env` builds."""
        if not argv:
            raise ValueError("a retained sandbox exec needs an argv")
        command = [self.backend.docker_binary, "exec"]
        if interactive:
            command.append("--interactive")
        if tty:
            command.append("--tty")
        command += [
            "--user",
            f"{user_uid if user_uid is not None else self.backend.uid}:"
            f"{user_gid if user_gid is not None else self.backend.gid}",
            "--workdir",
            workdir,
        ]
        for key, value in sorted((env or {}).items()):
            if not key or "=" in key or "\x00" in key or "\x00" in value:
                raise ValueError(f"invalid environment entry {key!r}")
            command += ["--env", key if _exec_env_by_name(key) else f"{key}={value}"]
        command.append(container_id or spec.container_name)
        if self.backend.runtime == KATA_RUNTIME:
            command += list(_UNPRIVILEGED_EXEC)
            if not interactive:
                # Kata leaves an unattached stdin pipe open; give the command a real EOF.
                command += ["/bin/sh", "-c", 'exec "$@" </dev/null', "sh"]
        command += argv
        return command

    @staticmethod
    def exec_client_env(env: dict[str, str] | None = None) -> dict[str, str]:
        """The Docker CLI environment: this process's own, plus the values passed by name."""
        client = {**os.environ}
        client.update({key: value for key, value in (env or {}).items() if _exec_env_by_name(key)})
        return client

    def exec_capture(
        self,
        spec: ChatSandboxSpec,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        workdir: str = CHAT_WORKDIR,
        timeout_s: float = 60,
        input_bytes: bytes | None = None,
        stdin: BinaryIO | None = None,
        user_uid: int | None = None,
        user_gid: int | None = None,
        observer: StageObserver | None = None,
        expected_container_id: str | None = None,
        max_stdout_bytes: int = EXEC_CAPTURE_LIMIT_BYTES,
        headroom: bool = True,
    ) -> subprocess.CompletedProcess[bytes]:
        """Run one bounded command and capture its bytes.

        The capture holds at most ``max_stdout_bytes`` of stdout and
        :data:`EXEC_CAPTURE_LIMIT_BYTES` of stderr: any process running as the exec's user can write
        to its pipes. A command that passes a limit is killed and raises
        :class:`~cloud_agent_host.bounded_output.OutputLimitExceeded`.

        ``expected_container_id`` fences the exec on that exact container, inspected first;
        otherwise a proven container is entered by id (:meth:`ExactContainer.exec_target`).

        A command that a full sandbox refused runs again with room of its own
        (:mod:`.process_headroom`), unless ``headroom`` is false.
        """
        current, proven = self.exact.exec_target(spec, expected_container_id)
        data: bytes | memoryview | None = input_bytes
        # On Kata the end of an input ends the outputs too, so it is not passed on (:mod:`.exec_input`).
        counted = self.backend.runtime == KATA_RUNTIME
        if counted:
            if stdin is not None:
                data, stdin = rest_of_file(stdin), None
            if data:
                argv = with_counted_input(argv, len(data))
            else:
                # Attaching and closing an empty stdin can wedge the shim: the command reads
                # /dev/null.
                data = None
        interactive = stdin is not None or data is not None
        command = self.build_exec_command(
            spec,
            argv,
            env=env,
            workdir=workdir,
            interactive=interactive,
            user_uid=user_uid,
            user_gid=user_gid,
            container_id=current.container_id,
        )
        capture = partial(
            capture_bounded,
            command,
            env=self.exec_client_env(env),
            input=data,
            stdin=stdin,
            keep_input_open=counted,
            timeout=timeout_s,
            max_stdout_bytes=max_stdout_bytes,
            max_stderr_bytes=EXEC_CAPTURE_LIMIT_BYTES,
        )
        try:
            with substage(observer, "exec"):
                result = capture()
                # Docker may have read some of ``stdin`` already.
                if headroom and stdin is None and refused_a_process(result):
                    result = self.headroom.run_again(current.container_id, capture)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError(f"chat sandbox exec failed: {exc}") from exc
        return self.exact.checked_exec(spec, proven, result)

    def process_count(self, spec: ChatSandboxSpec) -> int | None:
        """How many processes and threads the sandbox has, or ``None`` if Docker does not say."""
        current, _proven = self.exact.exec_target(spec)
        return self.headroom.processes(current.container_id)

    def pipe_member_exec(
        self,
        spec: ChatSandboxSpec,
        *,
        source_argv: list[str],
        source_uid: int,
        target_argv: list[str],
        target_uid: int,
        user_gid: int,
        timeout_s: float,
    ) -> tuple[subprocess.CompletedProcess[bytes], subprocess.CompletedProcess[bytes]]:
        """Stream one member exec's stdout into another member exec's stdin.

        They meet only in a pipe on this host, so a file private to one member UID reaches another
        without being widened in the container or staged where a sibling could read it. Returns
        ``(source, target)`` results carrying each command's bounded stderr tail.

        The target starts once the source has written. Input that ends empty while Kata starts the
        command wedges its shim: every later call into that sandbox hangs, its removal included, and
        Docker then removes no image either.
        """
        current, proven = self.exact.exec_target(spec)
        commands = (
            self.build_exec_command(
                spec,
                source_argv,
                workdir="/",
                user_uid=source_uid,
                user_gid=user_gid,
                container_id=current.container_id,
            ),
            self.build_exec_command(
                spec,
                target_argv,
                workdir="/",
                interactive=True,
                user_uid=target_uid,
                user_gid=user_gid,
                container_id=current.container_id,
            ),
        )
        deadline = time.monotonic() + timeout_s
        # Leaving waits for each process, so one that still runs is killed first.
        with contextlib.ExitStack() as running:
            try:
                source = running.enter_context(
                    subprocess.Popen(
                        commands[0],
                        env=self.exec_client_env(),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                )
                running.callback(source.kill)
                assert source.stdout is not None
                said = bytearray()
                if not begins_output(source, said, deadline=deadline, timeout=timeout_s):
                    [tail] = stderr_tails(
                        (source,), deadline=deadline, timeout=timeout_s, first=said
                    )
                    code = source.wait(timeout=max(0.0, deadline - time.monotonic()))
                    self.exact.checked_exec(
                        spec, proven, subprocess.CompletedProcess(commands[0], code, b"", tail)
                    )
                    raise SandboxError(
                        f"chat sandbox member pipe got nothing to copy (exit {code}): "
                        + tail.decode("utf-8", "replace")[-300:]
                    )
                try:
                    target = running.enter_context(
                        subprocess.Popen(
                            commands[1],
                            env=self.exec_client_env(),
                            stdin=source.stdout,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE,
                        )
                    )
                    running.callback(target.kill)
                finally:
                    # The target owns the read end; one that exits early ends the source on a broken
                    # pipe.
                    source.stdout.close()
                tails = stderr_tails(
                    (source, target), deadline=deadline, timeout=timeout_s, first=said
                )
                codes = [
                    process.wait(timeout=max(0.0, deadline - time.monotonic()))
                    for process in (source, target)
                ]
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise SandboxError(f"chat sandbox member pipe failed: {exc}") from exc
        results = [
            subprocess.CompletedProcess(command, code, b"", tail)
            for command, code, tail in zip(commands, codes, tails, strict=True)
        ]
        self.exact.checked_exec(spec, proven, results[0] if results[0].returncode else results[1])
        return results[0], results[1]
