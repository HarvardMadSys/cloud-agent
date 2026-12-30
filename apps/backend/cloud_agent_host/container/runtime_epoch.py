"""The epoch the Kata installer writes: which runtime is installed, and whether it is being changed."""

from __future__ import annotations

import json
import os
import pathlib
import stat
import uuid
from typing import Any

from cloud_agent_shared.errors import SandboxError

RUNTIME_STATE_PATH = "/run/agent-kata-runtime/epoch.json"


def _file_identity(observed: os.stat_result) -> list[int]:
    return [
        observed.st_dev,
        observed.st_ino,
        observed.st_size,
        observed.st_mtime_ns,
        observed.st_ctime_ns,
    ]


def _require_safe_mode(observed: os.stat_result, *, directory: bool, root: bool) -> None:
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not expected(observed.st_mode)
        or observed.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        or (root and observed.st_uid != 0)
    ):
        raise SandboxError("runtime qualification marker has unsafe ownership or permissions")


def _read_marker(path: str, *, root: bool) -> tuple[str, list[int]] | None:
    """Read a bounded regular marker without following its file or directory symlink."""
    target = pathlib.Path(path)
    try:
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise SandboxError("runtime qualification marker directory cannot be trusted") from exc
    try:
        if root:
            _require_safe_mode(os.fstat(directory), directory=True, root=True)
        try:
            descriptor = os.open(
                target.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise SandboxError("runtime qualification marker cannot be trusted") from exc
        with os.fdopen(descriptor, "rb") as source:
            before = os.fstat(source.fileno())
            _require_safe_mode(before, directory=False, root=root)
            raw = source.read(4097)
            after = os.fstat(source.fileno())
            if len(raw) > 4096 or _file_identity(before) != _file_identity(after):
                raise SandboxError("runtime qualification marker changed while being read")
            try:
                return raw.decode("utf-8").strip(), _file_identity(after)
            except UnicodeDecodeError as exc:
                raise SandboxError("runtime qualification marker is not UTF-8") from exc
    except OSError as exc:
        raise SandboxError("runtime qualification marker could not be read") from exc
    finally:
        os.close(directory)


def check_runtime_state(path: str = RUNTIME_STATE_PATH) -> dict[str, Any] | None:
    """Refuse an unsafe or changing runtime; absence permits only a full probe."""
    marker = _read_marker(path, root=True)
    if marker is None:
        return None
    raw, identity = marker
    try:
        state = json.loads(raw)
        if not isinstance(state, dict) or type(state.get("version")) is not int:
            raise ValueError("invalid version")
        if state["version"] != 1 or state.get("state") not in {"ready", "updating"}:
            raise ValueError("invalid state")
        if not isinstance(state.get("generation"), str):
            raise ValueError("invalid generation")
        generation = str(uuid.UUID(state["generation"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise SandboxError("runtime qualification epoch is malformed") from exc
    if state["state"] == "updating":
        raise SandboxError("Kata runtime is being updated; refusing to accept a turn")
    return {"generation": generation, "identity": identity}
