"""Deciding whether a stdio server may start in the task's sandbox.

A launch names one exact release of one package, so what runs is what its owner
saw, and it runs as an argument vector, never through a shell.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.sandbox_mcp import SANDBOX_MCP_COMMANDS, SECRET_PREFIX

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.mcp.models import LaunchSpec

MAX_ENV_ENTRIES = 64
MAX_ARGV_BYTES = 8192

_PINNED_NPM = re.compile(r"^(?P<name>(?:@[^/@]+/)?[^@/][^@]*)@(?P<version>[^@]+)$")
#: ``name[extra,...]`` is one package with optional parts: ``browser-use[cli]==0.7.10``.
_PINNED_PYPI = re.compile(
    r"^(?P<name>[A-Za-z0-9._-]+(?:\[[A-Za-z0-9._,-]+\])?)\s*(?:==|>=|~=)\s*(?P<version>.+)$"
)
#: ``latest``, ``^1.2`` or ``>=1`` would change under the user.
_EXACT_VERSION = re.compile(
    r"^(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){1,3}(?:[-+.][0-9A-Za-z.-]+)?$"
)


def is_exact_release(version: str) -> bool:
    """Whether ``version`` names one release, as a sandbox server's package must."""
    return _EXACT_VERSION.match(version) is not None


class LaunchPlanError(ValueError):
    """Raised when a launch spec cannot be expressed as a plan."""

    def __init__(self, message: str, *, kind: str = "launch_failed") -> None:
        super().__init__(message)
        self.kind = kind


def split_package_reference(reference: str) -> tuple[str, str | None]:
    """Split ``name@version`` / ``name==version`` into its two halves."""
    candidate = reference.strip()
    if not candidate:
        raise LaunchPlanError("a package reference cannot be empty")
    if candidate.startswith("http://") or candidate.startswith("https://"):
        # A tarball URL carries no version to pin.
        raise LaunchPlanError(
            "install this server from a package name rather than a URL so its version can be pinned"
        )
    for pattern in (_PINNED_NPM, _PINNED_PYPI):
        match = pattern.match(candidate)
        if match:
            return match.group("name"), match.group("version").strip()
    return candidate, None


def check_launch(spec: LaunchSpec) -> None:
    """Refuse a launch the sandbox's MCP gateway would not run.

    It takes ``npx`` or ``uvx`` by name with one exactly pinned package, and no
    working directory: the server already has the workspace.
    """
    if spec.command not in SANDBOX_MCP_COMMANDS:
        raise LaunchPlanError(
            f"a sandbox server starts with npx or uvx and one pinned package, not {spec.command!r}"
        )
    if spec.cwd:
        raise LaunchPlanError("a sandbox server runs in the workspace; it takes no cwd")
    if len(shlex.join(spec.argv()).encode()) > MAX_ARGV_BYTES:
        raise LaunchPlanError("this launch command is longer than the sandbox will accept")
    if len(spec.env) > MAX_ENV_ENTRIES:
        raise LaunchPlanError("this launch command sets more environment variables than allowed")
    index = package_index(spec.args)
    if index is None:
        raise LaunchPlanError(f"{spec.command} needs a package to run")
    reference = spec.args[index]
    package, version = split_package_reference(reference)
    if version is None:
        raise LaunchPlanError(
            f"pin {package!r} to an exact version. A server that installs "
            f"{package!r} unpinned runs whatever the registry publishes next, in a "
            "sandbox that holds your credentials.",
            kind="unpinned_package",
        )
    if not is_exact_release(version):
        raise LaunchPlanError(
            f"pin {package!r} to an exact release (for example {package}@1.2.3), not {version!r}",
            kind="unpinned_package",
        )
    if spec.command == "uvx" and "==" not in reference:
        raise LaunchPlanError(
            f"pin {package!r} with == to an exact release", kind="unpinned_package"
        )


def package_index(args: Sequence[str]) -> int | None:
    """Which argument names a runner's package: the first that is not a flag (``npx -y pkg``)."""
    return next((i for i, arg in enumerate(args) if not arg.startswith("-")), None)


def declared_secret_names(env: Mapping[str, str]) -> list[str]:
    """Every ``secret://NAME`` a launch's environment refers to, sorted."""
    return sorted(
        {
            value.removeprefix(SECRET_PREFIX)
            for value in env.values()
            if value.startswith(SECRET_PREFIX)
        }
    )


def _program(spec: Mapping[str, Any]) -> tuple[str, ...]:
    """What an edit must leave alone for a program to keep its keys: all but the package's release."""
    command = str(spec.get("command") or "")
    args = tuple(str(arg) for arg in spec.get("args") or ())
    index = package_index(args) if command in SANDBOX_MCP_COMMANDS else None
    if index is not None:
        with suppress(LaunchPlanError):
            package = split_package_reference(args[index])[0]
            return (command, *args[:index], package, *args[index + 1 :])
    return (command, *args)


def edited_secret_env(
    row: Mapping[str, Any], rendered: Mapping[str, Any] | None, keys: Mapping[str, str]
) -> tuple[dict[str, Any], dict[str, str]]:
    """The launch an edit stores, with the keys it keeps, and the keys the edit sets.

    ``rendered`` is the submitted launch, or ``None`` when only keys change. Each
    name it references keeps its stored ciphertext unless ``keys`` sets it, and only
    with the same program (:func:`_program`): another one must be sent them again.
    """
    stored = row.get("launch_spec")
    stored = stored if isinstance(stored, Mapping) else {}
    if rendered is None and not stored.get("command"):
        raise LaunchPlanError("a stdio connection needs a command")
    source = stored if rendered is None else rendered
    edited = {key: value for key, value in source.items() if key != "env_secrets"}
    env = {str(key): str(value) for key, value in (edited.get("env") or {}).items()}
    wanted = declared_secret_names(env)
    sealed = stored.get("env_secrets")
    sealed = sealed if isinstance(sealed, Mapping) else {}
    setting = {name: keys[name] for name in wanted if keys.get(name)}
    kept = {name: str(sealed[name]) for name in wanted if name in sealed and name not in setting}
    if kept and rendered is not None and _program(rendered) != _program(stored):
        raise LaunchPlanError(
            "this edit runs a different program, so it is not given the stored keys; "
            "send them again: " + ", ".join(sorted(kept))
        )
    if kept:
        edited["env_secrets"] = kept
    return edited, setting
