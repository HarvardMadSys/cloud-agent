"""Bounded descriptions of failures around a stop, safe to log.

A failure can carry text that a storage provider or Docker wrote, which is never logged: only a
bounded type name, and which step of the bridge's release after a clean Docker stop failed.
"""

from __future__ import annotations

import re
import subprocess
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec

logger = get_logger("cloud_agent_host.archive_failure_diagnostics")

_ARCHIVE_ERROR_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_HEX = re.compile(r"[0-9a-f]{12,128}")


def _safe_id(value: object) -> str:
    return value if isinstance(value, str) and _ID.fullmatch(value) else "invalid"


def _container(value: object) -> str:
    """A Docker id's short form, as ``docker ps`` prints it."""
    return value[:12] if isinstance(value, str) and _HEX.fullmatch(value) else "invalid"


def _render(value: object) -> str:
    """One value for the text format; a sentence is quoted."""
    if isinstance(value, list):
        return ",".join(map(str, value)) or "none"
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return str(value).lower()
    text = str(value)
    return f'"{text}"' if " " in text else text


def _safe_error_type(error: BaseException) -> str:
    """Return only a bounded Python type name, never an exception message."""
    name = type(error).__name__
    return name if _ARCHIVE_ERROR_TOKEN.fullmatch(name) else "Error"


#: How the exact network release says it failed, by the start of its message, and which step that
#: was. Some go on with Docker's own output, which is never logged.
NETWORK_RELEASE_FAILURES: tuple[tuple[str, str], ...] = (
    ("Docker network inspect failed: ", "inspect"),
    ("Docker returned an invalid network inspection", "inspect"),
    ("chat sandbox inspect failed: ", "inspect"),
    ("Docker returned an invalid chat sandbox inspection", "inspect"),
    ("Docker returned invalid group-network endpoints", "inspect"),
    ("inactive group network could not be removed: ", "remove"),
    ("Docker lifecycle command failed: ", "docker_command"),
    ("refusing to remove a network outside this chat/generation", "ownership"),
    ("retained chat is attached to network ", "foreign_network"),
    ("Docker name is occupied by a container outside this chat/generation", "identity"),
    ("chat sandbox restarted during network release", "restarted"),
    ("stopped chat sandbox network identity changed during release", "network_identity"),
    ("group network reappeared during stopped intent cleanup", "network_identity"),
    ("stopped chat sandbox network intent could not be cleared", "network_intent"),
    ("stopped chat sandbox still retains its group network intent", "network_intent"),
    ("refusing to release networking from a running chat sandbox", "restarted"),
    ("chat sandbox could not be stopped: ", "stop"),
    ("chat sandbox stopped into unexpected state ", "stop"),
    ("refusing to treat a paused chat sandbox as cleanly stopped", "stop"),
)
#: ``container <id> could not leave network '<name>': <stderr>``.
_DISCONNECT = re.compile(r"container [0-9a-f]{1,12} could not leave network ")
#: ``group network '<name>' contains an unexpected peer``.
_UNEXPECTED_PEER = re.compile(r"group network .* contains an unexpected peer")


def network_release_category(error: BaseException) -> str:
    """Which step of the exact network release failed, or ``unknown``."""
    if isinstance(error, RetainedChatLost):
        return "identity"
    text = str(error)
    if _DISCONNECT.match(text):
        return "disconnect"
    if _UNEXPECTED_PEER.fullmatch(text):
        return "unexpected_peer"
    for prefix, category in NETWORK_RELEASE_FAILURES:
        if text.startswith(prefix):
            return category
    return "unknown"


def _command_failure(error: BaseException) -> dict[str, Any]:
    """The timeout or operating-system error number under a Docker command failure."""
    current: BaseException | None = error
    for _ in range(8):
        if current is None:
            break
        if isinstance(current, subprocess.TimeoutExpired):
            return {"timeout": True}
        if isinstance(current, OSError) and isinstance(current.errno, int):
            return {"errno": current.errno}
        current = current.__cause__
    return {}


@contextmanager
def logged_network_release_failure(spec: ChatSandboxSpec, container_id: str) -> Iterator[None]:
    """Log a failed bridge release after a clean Docker stop, then raise it unchanged."""
    try:
        yield
    except Exception as error:
        fields: dict[str, Any] = {
            "phase": "network_release",
            "sandbox_id": _safe_id(spec.sandbox_id),
            "generation": spec.generation,
            "container": _container(container_id),
        }
        try:
            fields.update(
                error=_safe_error_type(error),
                category=network_release_category(error),
                **_command_failure(error),
            )
        except Exception:
            fields["error"] = "unclassified"
        summary = " ".join(f"{key}={_render(value)}" for key, value in fields.items())
        logger.error(
            "stopped sandbox network release failed: %s",
            summary,
            extra={"event": "sandbox_final_network_release_failed", **fields},
        )
        raise
