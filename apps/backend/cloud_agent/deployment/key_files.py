"""Read the deployment keys a control-plane process needs from the ``agent-keys`` volume.

Runs when ``cloud_agent`` is imported, so a process started by ``compose exec`` or a

healthcheck, which no image entrypoint covers, sees the keys too. Kept apart from

``deployment_keys`` so the package import loads only this.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping

#: Where the ``keys`` service and every consumer mount the ``agent-keys`` volume.
KEYS_DIR = Path("/run/cloud-agent/keys")

DATABASE_URL = "AGENT_DATABASE_URL"
LOCAL_SESSION_SECRET = "AGENT_LOCAL_SESSION_SECRET"
SETTINGS_ROOT = "AGENT_SETTINGS_ENCRYPTION_KEY"

#: What a control-plane process reads. Not the bundled database's password, which is the Postgres
#: user's file: the connection carries it.
FILLED = (DATABASE_URL, LOCAL_SESSION_SECRET, SETTINGS_ROOT)


def read(directory: Path, name: str) -> str:
    """One stored value, byte for byte: a key's spaces are part of the key."""
    try:
        return (directory / name).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def given(environ: Mapping[str, str], name: str) -> str:
    """The environment's value as it is; empty or only spaces counts as unset."""
    value = environ.get(name) or ""
    return value if value.strip() else ""


def fill_environment(environ: MutableMapping[str, str], keys: Path = KEYS_DIR) -> list[str]:
    """Set each key the environment leaves unset from its stored file.

    Returns the names filled, never their values. Without the volume nothing changes.
    """
    if not keys.is_dir():
        return []
    filled = []
    for name in FILLED:
        if given(environ, name):
            continue
        try:
            value = read(keys, name)
        except OSError:
            continue
        if value:
            environ[name] = value
            filled.append(name)
    return filled
