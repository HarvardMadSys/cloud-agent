"""Read the deployment keys a control-plane process needs from the ``agent-keys`` volume.

The Compose ``keys`` service (:mod:`cloud_agent.deployment.deployment_keys`)
keeps one file per key in the volume, mounted read-only at :data:`KEYS_DIR` in
every control-plane container. :func:`fill_environment` runs when the
``cloud_agent`` package is imported, so every Python process of the image sees
the keys however it was started: as the service, by ``compose run``, by
``compose exec`` or by a healthcheck. Neither of the last two goes through an
image entrypoint, which is why this is not one.

Kept apart from ``deployment_keys`` so the package import loads only this.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping

#: Where the ``keys`` service and every consumer mount the ``agent-keys`` volume.
KEYS_DIR = Path("/run/cloud-agent/keys")

DATABASE_URL = "AGENT_DATABASE_URL"
LOCAL_SESSION_SECRET = "AGENT_LOCAL_SESSION_SECRET"
SETTINGS_ROOT = "AGENT_SETTINGS_ENCRYPTION_KEY"
#: The settings root's name before ``AGENT_SETTINGS_ENCRYPTION_KEY``. Nothing
#: reads it as a root; :func:`retired_settings_root` stops a start that would
#: otherwise run without the key its saved settings were encrypted under.
RETIRED_SETTINGS_ROOT = "AGENT_SESSION_SECRET"
#: What an operator is told to do, in full: the key is the value, not its
#: name, so the same value under the new name reads every saved setting.
SETTINGS_ROOT_MOVED = (
    f"{RETIRED_SETTINGS_ROOT} is no longer read as the settings root key. Set "
    f"{SETTINGS_ROOT} to the same value in this deployment's environment (its .env); "
    "every saved setting stays readable, because the key is the value, not its name. "
    f"Then remove {RETIRED_SETTINGS_ROOT}, from the agent-keys volume too if it is "
    "stored there (docs/developer/upgrade-notes.md)."
)

#: What a control-plane process reads from the volume. The bundled database's
#: password is not among them: it is the Postgres user's file, and the
#: connection carries it.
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


def retired_settings_root(environ: Mapping[str, str], keys: Path = KEYS_DIR) -> str:
    """Why this start must stop for the retired settings root; empty when it need not.

    It must when the retired name is given, in the environment or the volume,
    and the settings root key is not: the settings were saved under that value.
    Without the root key, a volume file it cannot read stops it too, because
    the retired name may be what that file holds.
    """
    try:
        if (given(environ, SETTINGS_ROOT) or read(keys, SETTINGS_ROOT)).strip():
            return ""
        retired = given(environ, RETIRED_SETTINGS_ROOT) or read(keys, RETIRED_SETTINGS_ROOT)
    except OSError as exc:
        return (
            f"The agent-keys volume could not be read ({type(exc).__name__}), so this "
            f"start cannot tell whether {RETIRED_SETTINGS_ROOT} still holds the settings "
            f"root key. Let this service read the volume's files, or set {SETTINGS_ROOT}."
        )
    return SETTINGS_ROOT_MOVED if retired.strip() else ""


class RetiredSettingsRoot(RuntimeError):
    """The settings root key is given only under its retired name."""


def refuse_retired_settings_root(
    environ: Mapping[str, str] | None = None, keys: Path = KEYS_DIR
) -> None:
    """Stop a control-plane start that :func:`retired_settings_root` refuses.

    Raises:
        RetiredSettingsRoot: Says what to set and what to remove, never a value.
    """
    if moved := retired_settings_root(os.environ if environ is None else environ, keys):
        raise RetiredSettingsRoot(moved)


def fill_environment(environ: MutableMapping[str, str], keys: Path = KEYS_DIR) -> list[str]:
    """Set each key the environment leaves unset from its stored file.

    An environment value still wins. Without the volume (a development
    checkout, the tests, another image) nothing changes. Returns the names
    filled, never their values.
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
