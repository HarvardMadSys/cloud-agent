"""Deciding whether a stdio server may start in the task's sandbox.

A launch names one exact release of one package, so what runs is what its owner
saw, and it runs as an argument vector, never through a shell.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.sandbox_mcp import (
    MAX_SANDBOX_MCP_ARGS,
    MAX_SANDBOX_MCP_ENV_VALUE,
    NPM_CREDENTIAL_PATTERN,
    RESERVED_ENV_PATTERN,
    SANDBOX_MCP_COMMANDS,
    SECRET_PREFIX,
    environment_references,
)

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


#: The one form of a pinned package that each runner reads as a release of its registry.
_REFERENCE = {
    # npm reads ``1.2`` as a range.
    "npx": re.compile(
        r"(?:@[\w][\w.~-]*/)?[A-Za-z0-9][\w.~-]*@\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?",
        re.ASCII,
    ),
    "uvx": re.compile(
        r"[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9._,-]+\])?\s*==\s*[0-9A-Za-z.+-]+"
    ),
}


@dataclass(frozen=True)
class _Options:
    """What a launch may give a runner before the package or its command.

    None installs another package, reads options from a file or runs a command of its own.
    """

    #: Name the package as their next argument; one of its commands follows.
    package: frozenset[str]
    flags: frozenset[str]
    #: Take a value, after ``=`` or as the next argument.
    valued: frozenset[str]


_OPTIONS = {
    "npx": _Options(
        package=frozenset({"-p", "--package"}),
        flags=frozenset(
            {"-y", "--yes", "-q", "--quiet", "-s", "--silent", "--prefer-online"}
            | {"--prefer-offline", "--ignore-scripts"}
        ),
        valued=frozenset({"--loglevel", "--registry"}),
    ),
    "uvx": _Options(
        package=frozenset({"--from"}),
        flags=frozenset(
            {"-q", "--quiet", "-v", "--verbose", "-n", "--no-cache", "--isolated", "--refresh"}
            | {"--offline", "--no-config", "--no-progress", "--native-tls", "--system-certs"}
            | {"--managed-python", "--no-managed-python", "--no-python-downloads", "--no-build"}
        ),
        valued=frozenset(
            {"-p", "--python", "--prerelease", "--index", "--default-index", "-i", "--index-url"}
            | {"--extra-index-url", "--index-strategy", "--python-preference"}
        ),
    ),
}
#: ``npx`` reads each as an option that takes a value, so it would take the package or the server's
#: next option with it. The gateway turns npm's audit and funding notes off itself, and a package is
#: always installed.
_DROPPED = {"npx": frozenset({"--no-install", "--no-audit", "--no-fund"}), "uvx": frozenset()}
#: npm's options for one scope or one registry host, which hold that name themselves.
_NPM_SCOPE = re.compile(r"--@[^=/\s]+:registry=.+")
_NPM_CREDENTIAL = re.compile(NPM_CREDENTIAL_PATTERN)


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
    if len(spec.args) > MAX_SANDBOX_MCP_ARGS or (
        len(shlex.join(spec.argv()).encode()) > MAX_ARGV_BYTES
    ):
        raise LaunchPlanError("this launch command is longer than the sandbox will accept")
    _check_environment(spec)
    _check_no_key_in_arguments(spec)
    index = package_index(spec.command, spec.args)
    if index is None:
        raise LaunchPlanError(
            f"{spec.command} needs a package to run, and its command where an option names it"
        )
    reference = spec.args[index]
    package, version = split_package_reference(reference)
    if version is None:
        raise LaunchPlanError(
            f"pin {package!r} to an exact version. A server that installs "
            f"{package!r} unpinned runs whatever the registry publishes next, in a "
            "sandbox that holds your credentials.",
            kind="unpinned_package",
        )
    example = f"{package}{'==' if spec.command == 'uvx' else '@'}1.2.3"
    if not is_exact_release(version):
        raise LaunchPlanError(
            f"pin {package!r} to an exact release (for example {example}), not {version!r}",
            kind="unpinned_package",
        )
    if not _REFERENCE[spec.command].fullmatch(reference):
        form = "name==1.2.3" if spec.command == "uvx" else "name@1.2.3"
        raise LaunchPlanError(
            f"name the package {spec.command} runs as {form}, not {reference!r}",
            kind="unpinned_package",
        )


def _check_environment(spec: LaunchSpec) -> None:
    """Refuse an environment the host would not take, or one that sets what is not the server's."""
    if len(spec.env) > MAX_ENV_ENTRIES:
        raise LaunchPlanError("this launch command sets more environment variables than allowed")
    if reserved := [name for name in spec.env if re.match(RESERVED_ENV_PATTERN, name)]:
        raise LaunchPlanError(f"a sandbox server cannot set {', '.join(reserved)}; remove it")
    for name, value in spec.env.items():
        if len(value) > MAX_SANDBOX_MCP_ENV_VALUE:
            raise LaunchPlanError(
                f"the value of {name[:64]} is longer than {MAX_SANDBOX_MCP_ENV_VALUE} characters"
            )


def _check_no_key_in_arguments(spec: LaunchSpec) -> None:
    """Refuse a key of the server's own in an argument, which every process of a sandbox can read."""
    if name := key_in_an_argument(spec):
        raise LaunchPlanError(
            f"the key {name} is given to a sandbox server in its environment, never in an argument"
        )


def key_in_an_argument(spec: LaunchSpec) -> str | None:
    """The first of the server's own keys that an argument names, where it may not.

    ``mcp-remote`` fills ``${NAME}`` in a ``--header`` from its environment itself, so there the
    gateway leaves the name as written.
    """
    keys = set(declared_secret_names(spec.env))
    index = None
    if spec.command in SANDBOX_MCP_COMMANDS:
        with suppress(LaunchPlanError):  # an option no launch may give, which check_launch refuses
            index = package_index(spec.command, spec.args)
    fills_headers = index is not None and spec.args[index].partition("@")[0] == "mcp-remote"
    for at, arg in enumerate(spec.args):
        in_header = fills_headers and at > 0 and spec.args[at - 1] == "--header"
        kept = {name for name in keys if in_header and spec.env.get(name) == SECRET_PREFIX + name}
        if spec.command == "npx" and _NPM_CREDENTIAL.fullmatch(arg):
            continue
        named = sorted((keys - kept) & environment_references(arg))
        if arg.startswith(SECRET_PREFIX):
            named.append(arg.removeprefix(SECRET_PREFIX)[:64])
        if named:
            return named[0]
    return None


def plain_args(command: str, args: Sequence[str]) -> tuple[str, ...]:
    """``args`` with the runner's own options written the way :func:`check_launch` takes them.

    ``--package=name`` becomes two arguments, and the ``npx`` options that would take the argument
    after them are left out. The package, its command and what follows are returned as they are.
    """
    if command not in _OPTIONS:
        return tuple(args)
    options = _OPTIONS[command]
    plain: list[str] = []
    at = 0
    while at < len(args) and args[at].startswith("-") and args[at] != "--":
        name, has_value, value = args[at].partition("=")
        if args[at] in options.package | options.valued:
            plain += args[at : at + 2]
            at += 2
            continue
        if name in options.package and name.startswith("--") and has_value:
            plain += [name, value]
        elif args[at] not in _DROPPED[command]:
            plain.append(args[at])
        at += 1
    return (*plain, *args[at:])


def package_index(command: str, args: Sequence[str]) -> int | None:
    """Which argument names the one package that ``command``, a runner's name, installs.

    It is the first that is no option (``npx -y pkg``), or the one ``--from`` or ``--package``
    names, with a command of that package after it. The rest is the server's own. An option
    that a launch may not give is refused.
    """
    named: int | None = None
    at = 0
    while at < len(args) and args[at].startswith("-"):
        if args[at] == "--":
            at += 1
            break
        if args[at] in _OPTIONS[command].package and named is None:
            named = at + 1
            at += 2
        else:
            at += _option_length(command, args[at : at + 2])
    if at >= len(args):  # no package, or none of its commands
        return None
    return at if named is None else named


def _option_length(command: str, args: Sequence[str]) -> int:
    """How many arguments the option that ``args`` begins with takes, itself included."""
    options = _OPTIONS[command]
    name, has_value, _value = args[0].partition("=")
    if name in options.valued:
        if has_value:
            return 1
        if not args[-1].startswith("-"):
            return 2
        raise LaunchPlanError(f"the {command} option {name} needs a value")
    if args[0] in options.flags:
        return 1
    if command == "npx" and (_NPM_SCOPE.fullmatch(args[0]) or _NPM_CREDENTIAL.fullmatch(args[0])):
        return 1
    if name in options.package:
        raise LaunchPlanError(f"give {command} one package, as an argument of its own after {name}")
    raise LaunchPlanError(f"a sandbox server cannot give {command} the option {name[:64]!r}")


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
    args = plain_args(command, [str(arg) for arg in spec.get("args") or ()])
    with suppress(LaunchPlanError):
        index = package_index(command, args) if command in SANDBOX_MCP_COMMANDS else None
        if index is not None:
            package = split_package_reference(args[index])[0]
            return (command, *args[:index], package, *args[index + 1 :])
    return (command, *args)


def same_server(launch: Mapping[str, Any], stored: Mapping[str, Any]) -> bool:
    """Whether two launches start one server: the same program with the same settings.

    Neither the package's release nor a key's value is compared.
    """
    env, other = launch.get("env") or {}, stored.get("env") or {}
    return (
        _program(launch) == _program(stored)
        and env.keys() == other.keys()
        and all(
            value == other[name] or SECRET_PREFIX in (value + other[name])
            for name, value in env.items()
        )
    )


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
