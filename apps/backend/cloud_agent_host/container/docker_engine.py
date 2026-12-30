"""Docker commands for retained chats, with plain inspects read from the daemon's socket.

A chat's start makes ten to thirty ``docker ... inspect`` calls, and each pays the CLI's own
startup, around 25 ms, for an answer the Engine API gives in under a millisecond. So
:func:`run_docker` answers exactly those reads (one or more references, no flags) from the API,
shaped as the CLI shapes them. Anything that changes something, any read with flags, and any read
the API does not answer plainly runs the CLI.

The API is used only where it is certainly the CLI's own daemon (:func:`engine_from_env`): an answer
from another daemon would be worse than a slow one.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import os
import socket
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote, urlencode

from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from _typeshed import WriteableBuffer

logger = logging.getLogger(__name__)

#: The API version every read names: the oldest a supported daemon serves
#: (``sandbox.DOCKER_MIN_API``), so a newer one still answers in the shape the readers expect.
API_VERSION = "1.48"

DEFAULT_SOCKET = "/var/run/docker.sock"

#: The objects whose plain inspect is read here, and each one's API path.
_INSPECT_PATHS = {"container": "/containers/{}/json", "network": "/networks/{}"}


class DockerTimedOut(SandboxError):
    """Docker gave no answer in time, which says nothing of the object it was asked about."""


class _DeadlineSocket(socket.socket):
    """A socket whose receives all end by one deadline (monotonic), however slowly bytes arrive."""

    deadline = math.inf

    def recv_into(self, buffer: WriteableBuffer, nbytes: int = 0, flags: int = 0) -> int:
        """Receive as the socket would, waiting no later than :attr:`deadline`."""
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the Engine API did not answer in time")
        self.settimeout(remaining)
        return super().recv_into(buffer, nbytes, flags)


class _EngineConnection(http.client.HTTPConnection):
    """One HTTP/1.1 connection to the daemon's unix socket, whose every receive ends by ``deadline``."""

    def __init__(self, socket_path: str, *, deadline: float) -> None:
        super().__init__("localhost", timeout=max(0.0, deadline - time.monotonic()))
        self._socket_path = socket_path
        self._deadline = deadline

    def connect(self) -> None:
        """Connect to the socket instead of a TCP host."""
        sock = _DeadlineSocket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.deadline = self._deadline
        try:
            sock.settimeout(self.timeout)
            sock.connect(self._socket_path)
        except BaseException:
            sock.close()
            raise
        self.sock = sock


class DockerEngine:
    """Read containers and networks from the daemon's Engine API."""

    def __init__(self, socket_path: str = DEFAULT_SOCKET) -> None:
        self.socket_path = socket_path

    def inspect(
        self, argv: Sequence[str], *, timeout: float
    ) -> subprocess.CompletedProcess[str] | None:
        """The CLI's answer to a plain inspect ``argv``, or ``None`` to run the CLI.

        Raises :class:`DockerTimedOut` when the daemon does not answer within ``timeout``; it would
        hang the CLI too.
        """
        path = _INSPECT_PATHS.get(argv[1]) if len(argv) > 3 and argv[2] == "inspect" else None
        refs = argv[3:]
        if path is None or any(ref.startswith("-") for ref in refs):
            return None
        deadline = time.monotonic() + timeout
        found: list[object] = []
        missing: list[str] = []
        for ref in refs:
            answer = self._get(path.format(quote(ref, safe="")), deadline=deadline)
            if answer is None:
                return None
            status, body = answer
            message = body.get("message") if isinstance(body, dict) else None
            if status == 200 and isinstance(body, dict):
                found.append(body)
            elif status == 404 and isinstance(message, str):
                missing.append(f"Error response from daemon: {message}\n")
            else:
                return None
        return subprocess.CompletedProcess(
            list(argv), 1 if missing else 0, json.dumps(found), "".join(missing)
        )

    def archive(
        self, container_id: str, path: str, *, max_bytes: int, timeout: float
    ) -> bytes | None:
        """The tar stream ``docker cp`` reads for ``path``; ``None`` if unread or over ``max_bytes``.

        ``timeout`` bounds the whole read. Nothing here raises: the one caller has a way that needs
        no read.
        """
        query = urlencode({"path": path})
        connection = _EngineConnection(self.socket_path, deadline=time.monotonic() + timeout)
        try:
            connection.request(
                "GET",
                f"/v{API_VERSION}/containers/{quote(container_id, safe='')}/archive?{query}",
            )
            response = connection.getresponse()
            if response.status != 200:
                return None
            data = response.read(max_bytes + 1)
        except (OSError, http.client.HTTPException):
            return None
        finally:
            connection.close()
        return data if len(data) <= max_bytes else None

    def _get(self, path: str, *, deadline: float) -> tuple[int, object] | None:
        """One GET's status and decoded body, or ``None`` when it cannot be read."""
        if deadline <= time.monotonic():
            raise DockerTimedOut("Docker lifecycle command failed: the Engine API timed out")
        connection = _EngineConnection(self.socket_path, deadline=deadline)
        try:
            connection.request("GET", f"/v{API_VERSION}{path}")
            response = connection.getresponse()
            status, data = response.status, response.read()
        except TimeoutError as exc:
            raise DockerTimedOut(f"Docker lifecycle command failed: {exc}") from exc
        except (OSError, http.client.HTTPException):
            return None
        finally:
            connection.close()
        try:
            return status, json.loads(data)
        except ValueError:
            return None


def run_docker(
    argv: list[str], *, timeout: float, engine: DockerEngine | None = None
) -> subprocess.CompletedProcess[str]:
    """Run one Docker command, reading a plain inspect from ``engine`` when it answers."""
    answered = engine.inspect(argv, timeout=timeout) if engine is not None else None
    if answered is not None:
        return answered
    try:
        return subprocess.run(
            argv,
            env={**os.environ},
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, subprocess.TimeoutExpired) and "rm" in argv[1:3]:
            # A container whose shim no longer answers also keeps Docker from removing images.
            logger.error(
                "Docker did not finish a removal in %s seconds: %s",
                f"{timeout:g}",
                argv[-1],
                extra={"event": "docker_removal_hung", "removed": argv[-1]},
            )
        if isinstance(exc, subprocess.TimeoutExpired):
            raise DockerTimedOut(f"Docker lifecycle command failed: {exc}") from exc
        raise SandboxError(f"Docker lifecycle command failed: {exc}") from exc


def engine_from_env(env: Mapping[str, str]) -> DockerEngine | None:
    """The Engine API the Docker CLI reaches under ``env``, when that is certain.

    The CLI's own order: ``DOCKER_HOST``, then ``DOCKER_CONTEXT``, then the configuration's
    ``currentContext``, then the default socket. ``None`` keeps every read on the CLI: a daemon not
    on a unix socket, or a named context, which only the CLI can resolve.
    """
    host = env.get("DOCKER_HOST") or ""
    if host:
        scheme, _, path = host.partition("://")
        return DockerEngine(path) if scheme == "unix" and path else None
    context = env.get("DOCKER_CONTEXT") or _configured_context(env)
    return DockerEngine() if context == "default" else None


def _configured_context(env: Mapping[str, str]) -> str:
    """The context the CLI's configuration file selects; ``""`` when it cannot be read."""
    home = env.get("HOME") or os.path.expanduser("~")
    directory = env.get("DOCKER_CONFIG") or os.path.join(home, ".docker")
    try:
        config = json.loads(Path(directory, "config.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "default"
    except (OSError, ValueError):
        return ""
    context = config.get("currentContext") if isinstance(config, dict) else None
    return context if isinstance(context, str) and context else "default"
