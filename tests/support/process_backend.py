"""A sandbox backend without a sandbox: it runs an agent as a plain child process of this machine.

No program builds one. ``build_backend_from_env`` knows only backends that run in containers, so
:func:`on_processes` starts a real runner child on this backend where a test needs one.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from cloud_agent_host.bounded_output import ReadyThread
from cloud_agent_host.container.sandbox import (
    SandboxBackend,
    SandboxError,
    SandboxProcess,
    SandboxSpec,
    _PopenProcess,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class ProcessBackend(SandboxBackend):
    """Unisolated subprocess backend, which cannot claim a runnable job."""

    name = "process"

    def __init__(self, *, acknowledged_unsafe: bool = False) -> None:
        self._acknowledged = acknowledged_unsafe

    def check_ready(self) -> None:
        """Refuse to run unisolated unless explicitly acknowledged."""
        if not self._acknowledged:
            raise SandboxError(
                "the 'process' sandbox backend provides no isolation: the agent "
                "runs as the runner's own user, which means it can read the "
                "host and clone credentials out of /proc and act as the trusted "
                "runner."
            )

    def base_env(self) -> dict[str, str]:
        """The host's essentials: the agent runs on this host."""
        return {
            key: os.environ[key]
            for key in ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR")
            if key in os.environ
        }

    def spawn(self, spec: SandboxSpec) -> SandboxProcess:
        """Start the agent directly on this host."""
        with ReadyThread("sandbox-stderr") as stderr_thread:
            process = subprocess.Popen(
                spec.argv,
                cwd=spec.workdir,
                env=spec.env,
                stdin=subprocess.PIPE if spec.live_input else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            return _PopenProcess(process, stderr_thread=stderr_thread)


def recorded_preflight(
    backend: SandboxBackend, events: list[str]
) -> Callable[[SandboxBackend], None]:
    """Stands in for ``preflight``: it adds "full" to ``events``, and takes only ``backend``."""

    def preflight(given: SandboxBackend) -> None:
        assert given is backend
        events.append("full")

    return preflight


#: The runner's entry point with one name replaced before anything imports it from there.
_RUNNER = """\
import runpy, sys
sys.path.insert(0, {root!r})
from cloud_agent_host.container import sandbox
from tests.support.process_backend import ProcessBackend
sandbox.build_backend_from_env = lambda *_args, **_options: ProcessBackend(
    acknowledged_unsafe={acknowledged!r}
)
runpy.run_module("cloud_agent_host.runner", run_name="__main__", alter_sys=True)
"""


def on_processes(argv: list[str], *, acknowledged_unsafe: bool) -> list[str]:
    """The runner's command line ``argv``, for a child that runs on a :class:`ProcessBackend`."""
    python, *module, arguments = argv[0], *argv[1:3], argv[3:]
    assert module == ["-m", "cloud_agent_host.runner"]
    code = _RUNNER.format(
        root=str(Path(__file__).resolve().parents[2]), acknowledged=acknowledged_unsafe
    )
    return [python, "-c", code, *arguments]
