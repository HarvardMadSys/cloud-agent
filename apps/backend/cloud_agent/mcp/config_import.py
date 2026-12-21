"""Turning a pasted MCP configuration into connection drafts, without running it.

People already have MCP servers configured in half a dozen clients, and asking
them to retype a URL and a token is how a generic feature ends up used by
nobody. So the platform accepts the configuration they already have. What it
must not do is *execute* any of it: an imported ``command`` is a proposal that
becomes a launch plan only after the owner has seen what it would run, where,
and with which secrets.

Three dialects are recognised, because they are genuinely different and a
parser that assumes one produces confident nonsense on the others:

``mcpServers`` (Claude Code, Claude Desktop, Cursor)
    ``command`` / ``args`` / ``env`` for stdio, or ``url`` with an optional
    ``type`` of ``http`` / ``sse`` for remote.
``servers`` (VS Code ``.vscode/mcp.json``)
    The same two shapes under a different key, with ``type`` required and
    ``inputs`` declaring values the editor prompts for.
``mcp_servers`` (Codex ``config.toml``)
    TOML, where a remote server names its transport by carrying a ``url``.

The output is a :class:`ImportDraft` per server, carrying what the user must
still decide: whether a detected secret is kept, and which local paths the
server names that a chat cannot reach. Nothing here talks to a network, spawns
a process, or reads a file.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from cloud_agent.mcp.models import (
    MAX_LABEL_CHARS,
    AuthKind,
    HeaderAuth,
    InvalidEnvironmentName,
    LaunchSpec,
    Transport,
)
from cloud_agent_shared.storable_text import storable_text

#: Where an imported entry runs, decided by its shape: an address is a remote
#: service and a command is a program in each chat's sandbox. A ``command``
#: from somebody's laptop never runs on the control plane's own filesystem.
DraftLocation = Literal["remote", "sandbox"]

_SECRET_NAME = re.compile(
    r"authorization|authentication|\bauth\b|token|secret|key|password|passwd|credential"
    r"|(?:^|[^A-Za-z0-9])pat(?:$|[^A-Za-z0-9])|cookie",
    re.I,
)
_ENV_REFERENCE = re.compile(
    r"\$\{(?:(?:env|input):)?([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)"
)
_PATH_LIKE = re.compile(r"^(/|~[/\\]|[A-Za-z]:[\\/])")
_PATH_FLAGS = frozenset({"--directory", "--cwd", "--root", "--workspace", "--path"})

#: Header schemes a pasted ``Authorization`` value may carry. Anything else is
#: kept as one opaque value, because guessing the split would corrupt it.
_AUTH_SCHEMES = frozenset({"bearer", "token", "basic", "apikey", "key"})

#: Command runners whose value is an installable package. Recognising them is
#: what lets the platform pin a version instead of downloading ``latest`` on
#: every start.
_PACKAGE_RUNNERS: Mapping[str, str] = {
    "npx": "npm",
    "npm": "npm",
    "pnpm": "npm",
    "yarn": "npm",
    "bunx": "npm",
    "uvx": "pypi",
    "pipx": "pypi",
    "docker": "oci",
}


#: The longest paste the import reads, in characters. Every server a person
#: uses fits in a few kilobytes, and the bound keeps what one paste costs to
#: read small and fixed, whatever it holds.
_MAX_PASTE = 65_536

#: The most dots one line of a TOML paste may hold. Reading a dotted key costs
#: tomllib the square of its parts, and a key never spans lines, so this bounds
#: every key without a second parser. A server's lines hold a few dots (an
#: address, a version). A list of many addresses on one line is over it, and
#: its refusal says to split the line, or to paste that server as JSON, which
#: is read without this bound.
_TOML_LINE_DOTS = 64


class ImportError_(ValueError):
    """Raised when pasted configuration cannot be read as an MCP config."""


class _CrowdedLine(ValueError):
    """A line of a TOML paste holds more dots than the import reads."""


@dataclass(frozen=True)
class ImportSecret:
    """One value the imported configuration carries, or expects the user to give.

    ``value`` is present when the paste contained a literal, and ``None`` when
    the configuration referenced something the client would have supplied --
    ``${input:token}`` from VS Code, ``${env:TOKEN}`` from Codex. Both cases are
    reported to the user before anything is stored, because "we imported six
    secrets from your clipboard" is not something to discover afterwards.
    """

    name: str
    target: Literal["env", "header"]
    value: str | None = None
    #: True when the value came from the pasted text rather than a prompt.
    literal: bool = False

    def masked(self) -> str:
        """A display form that never contains the whole secret."""
        if self.value is None:
            return "(not provided)"
        if len(self.value) <= 4:
            return "*" * len(self.value)
        return f"{self.value[:2]}{'*' * 6}{self.value[-2:]}"


@dataclass(frozen=True)
class ImportDraft:
    """One server the user pasted, as a proposal they must still confirm."""

    label: str
    transport: Transport
    location: DraftLocation
    url: str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    launch: LaunchSpec | None = None
    auth_kind: AuthKind = AuthKind.NONE
    header_auth: HeaderAuth = field(default_factory=HeaderAuth)
    secrets: tuple[ImportSecret, ...] = ()
    #: Local paths the server's arguments name: paths on the user's machine,
    #: which a chat's sandbox cannot reach. Shown, never mounted.
    paths: tuple[str, ...] = ()
    #: The command runner, when the entry starts a package. Kept so the launch
    #: plan can pin a version rather than resolving ``latest`` every start.
    package_runner: str | None = None
    package_ecosystem: str | None = None
    warnings: tuple[str, ...] = ()

    def summary(self) -> dict[str, Any]:
        """Render the draft for the confirmation step.

        Secrets are masked and the launch is shown as an argument vector rather
        than a shell string, so what the user approves is what will run.
        """
        return {
            "label": self.label,
            "transport": self.transport.value,
            "location": self.location,
            "url": self.url,
            "argv": list(self.launch.argv()) if self.launch else [],
            "env_names": sorted(self.launch.env) if self.launch else [],
            "headers": sorted(self.headers),
            "secrets": [
                {"name": secret.name, "target": secret.target, "value": secret.masked()}
                for secret in self.secrets
            ],
            "paths": list(self.paths),
            "package": (
                {"runner": self.package_runner, "ecosystem": self.package_ecosystem}
                if self.package_runner
                else None
            ),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class ImportResult:
    """Every draft a paste produced, plus what could not be read."""

    drafts: tuple[ImportDraft, ...] = ()
    #: Entries that were present but could not be turned into a draft, each
    #: with the reason. Reported rather than raised: one bad server in a
    #: five-server paste should not lose the other four.
    rejected: tuple[tuple[str, str], ...] = ()
    dialect: str = "unknown"


def parse_import(text: str, *, format_hint: str | None = None) -> ImportResult:
    """Parse pasted configuration in any recognised dialect.

    ``format_hint`` may be ``"json"`` or ``"toml"``; without it the text is
    tried as JSON first, then TOML, which is enough to tell the dialects apart
    because a Codex config is never valid JSON and a JSON config is never valid
    TOML.
    """
    if len(text) > _MAX_PASTE:
        raise ImportError_(
            f"that configuration is longer than {_MAX_PASTE:,} characters; "
            "paste only the part that lists the MCP servers"
        )
    try:
        # A byte-order mark an editor saved before the text is not part of it;
        # json.loads refuses one, and it would hide that the paste opens with "{".
        return _read(text.removeprefix("\ufeff"), kind=(format_hint or "").lower())
    except RecursionError as exc:
        # Neither format bounds how deeply a document nests, and json.loads,
        # tomllib and str() of a nested value each follow a level with a call of
        # their own. A paste deeper than they can follow is refused like any
        # other unreadable one: no configuration nests more than a few levels.
        raise ImportError_("that configuration is nested too deeply to read") from exc


def _read(text: str, *, kind: str) -> ImportResult:
    """Decode ``text`` in the first format that reads it, and build its drafts."""
    payload: Any
    errors: dict[str, ValueError] = {}
    for candidate in _candidate_formats(kind):
        try:
            payload = json.loads(text) if candidate == "json" else _toml(text)
        except _CrowdedLine as exc:
            if errors and _looks_like_json(text):
                # Broken JSON: what JSON says is the reason, not TOML's line.
                errors[candidate] = exc
                continue
            # Not "neither JSON nor TOML": the paste may well be TOML, and that
            # line is what to change. What JSON said, when it was tried, follows.
            tried = "".join(f" ({name}: {error})" for name, error in errors.items())
            raise ImportError_(f"{exc}{tried}") from exc
        except (json.JSONDecodeError, tomllib.TOMLDecodeError, ValueError) as exc:
            errors[candidate] = exc
            continue
        return _from_mapping(payload, dialect=candidate)
    raise ImportError_(_unreadable(text, errors))


def _looks_like_json(text: str) -> bool:
    """Whether a paste is meant as JSON: no TOML document opens with "{"."""
    return text.lstrip().startswith("{")


#: Where ``tomllib`` says it stopped, at the end of its message (Python 3.12).
_TOML_WHERE = re.compile(
    r"^(?P<what>.*) \((?:at line (?P<line>\d+), column (?P<column>\d+)|at end of document)\)$"
)


def _where_it_stopped(exc: ValueError) -> tuple[str, str]:
    """A parser's reason, and where in the paste it stopped, in words."""
    if isinstance(exc, json.JSONDecodeError):
        return exc.msg, f"line {exc.lineno}, column {exc.colno}"
    found = _TOML_WHERE.match(str(exc))
    if found is None:
        return str(exc), ""
    if found["line"] is None:
        return found["what"], "the end"
    return found["what"], f"line {found['line']}, column {found['column']}"


def _unreadable(text: str, errors: dict[str, ValueError]) -> str:
    """Say, as a sentence for the person who pasted it, why a paste could not be read.

    One parser's reason is given: the format the paste is evidently meant in
    (JSON when it opens with "{", the format hinted when only one was tried,
    TOML otherwise), not both parsers' errors side by side (#1682).
    """
    meant = "json" if "json" in errors and (len(errors) == 1 or _looks_like_json(text)) else "toml"
    what, where = _where_it_stopped(errors[meant])
    stops = f"stops at {where}: {what}." if where else f"stops: {what}."
    if len(errors) == 1 or meant == "json":
        return f"This is not valid {meant.upper()}. It {stops}"
    return f"This is not valid JSON or TOML. Read as TOML, it {stops}"


def _toml(text: str) -> Any:
    r"""Decode TOML, refusing first a line with more dots than any key needs.

    Lines are split where TOML ends them, at ``\n``: a quoted key may hold any
    other line break, so splitting there too would let one key span two lines.
    """
    for number, line in enumerate(text.split("\n"), start=1):
        if line.count(".") > _TOML_LINE_DOTS:
            raise _CrowdedLine(
                f"line {number} holds more than {_TOML_LINE_DOTS} dots, more than the import "
                "reads in one line of TOML; split it across lines, for example one list item "
                "per line, or paste that server as JSON, which this limit does not apply to"
            )
    return tomllib.loads(text)


def _candidate_formats(kind: str) -> tuple[str, ...]:
    """Which parsers to try, in order, for a format hint."""
    if kind in ("json", "jsonc"):
        return ("json",)
    if kind in ("toml",):
        return ("toml",)
    return ("json", "toml")


def _from_mapping(payload: Any, *, dialect: str) -> ImportResult:
    """Build drafts from a decoded configuration document."""
    if not isinstance(payload, Mapping):
        raise ImportError_("an MCP configuration must be an object at the top level")
    _refuse_unstorable(payload)
    servers = _find_servers(payload)
    if servers is None:
        raise ImportError_(
            "no MCP servers found: expected an 'mcpServers', 'servers' or 'mcp_servers' key"
        )
    entries, declared_inputs = servers
    drafts: dict[str, ImportDraft] = {}
    rejected: list[tuple[str, str]] = []
    for key, raw in entries.items():
        # A server's name is its connection's label, trimmed as one added by hand is.
        name = str(key).strip()
        if len(name) > MAX_LABEL_CHARS:
            # Adding or editing a server by hand refuses such a label (422) too.
            rejected.append((name, f"the name should have at most {MAX_LABEL_CHARS} characters"))
            continue
        if not isinstance(raw, Mapping):
            rejected.append((name, "the entry is not an object"))
            continue
        if name in drafts:
            # The save is given each draft's location and missing values by its
            # name: two servers of one name would be given each other's.
            rejected.append((name, "another server in this configuration has the same name"))
            continue
        try:
            drafts[name] = _draft(name, raw, declared_inputs=declared_inputs)
        except ImportError_ as exc:
            rejected.append((name, str(exc)))
    return ImportResult(drafts=tuple(drafts.values()), rejected=tuple(rejected), dialect=dialect)


#: Where a walk stands in a document: the key or index it took last, and the
#: link it took that step from, or ``None`` at the top.
_Link = tuple[str | int, Any] | None

#: Characters of one key a refusal shows, and steps of a location it shows from
#: each end: enough to find the place, however long a key or deep a document is.
_SHOWN_KEY = 64
_SHOWN_STEPS = 8

#: What makes a key ambiguous to show bare: the separators a location uses, the
#: quotes that mark a key shown with them, and the ellipsis that marks a cut.
_SEPARATORS = re.compile(r"[.\[\]'\"\u2026]")


def _refuse_unstorable(payload: Mapping[str, Any]) -> None:
    r"""Refuse a document in which any string, a key included, cannot be stored.

    Postgres keeps NUL in neither ``text`` nor ``jsonb``, and a surrogate code
    point is not UTF-8: what :func:`storable_text` would replace. Every name and
    value an import keeps comes from the document, so one walk covers the label,
    address, headers, command, arguments and environment. The check every
    person's request body gets cannot see these characters: in the pasted text
    they are still escapes (``\u0000`` in JSON and TOML, ``\ud800`` in JSON).

    Each value waits on the stack with a link to where it was reached, not with
    its location spelled out: a location repeats every key above it, so spelling
    one out per value would cost the document's width times its keys' length.
    """
    pending: list[tuple[Any, _Link]] = [(payload, None)]
    while pending:
        value, at = pending.pop()
        if isinstance(value, str):
            if storable_text(value) != value:
                _refuse(value, at)
        elif isinstance(value, Mapping):
            for key, item in value.items():
                here = (key, at)
                if isinstance(key, str) and storable_text(key) != key:
                    _refuse(key, here)
                pending.append((item, here))
        elif isinstance(value, list):
            pending.extend((item, (index, at)) for index, item in enumerate(value))


def _refuse(text: str, at: _Link) -> None:
    """Refuse the document, saying which character ``text`` holds and where it is."""
    what = "a NUL character" if "\x00" in text else "half of a surrogate pair"
    raise ImportError_(f"{_location(at)} holds {what}, which cannot be saved")


def _location(at: _Link) -> str:
    """Spell out where a walk stands, top first: ``mcpServers.wiki.args[2]``.

    A long location keeps its first and last steps around an ellipsis, so the
    refusal stays one readable line.
    """
    steps: list[str] = []
    while at is not None:
        key, at = at
        steps.append(f"[{key}]" if isinstance(key, int) else "." + _shown_key(key))
    steps.reverse()
    if len(steps) > 2 * _SHOWN_STEPS:
        steps[_SHOWN_STEPS:-_SHOWN_STEPS] = ["\u2026"]
    return "".join(steps).removeprefix(".")


def _shown_key(key: str) -> str:
    """One key as a refusal shows it: storable, quoted when bare is unclear, and cut short.

    A key that is empty or only spaces, holds a character that does not print (a
    line break, an escape sequence), or holds a separator is quoted and escaped
    as Python quotes it, so a refusal can neither hide a step nor invent one.
    The cut comes last, so it bounds what is shown: one character can take ten
    to escape.
    """
    text = storable_text(key)
    bare = bool(text.strip()) and text.isprintable() and not _SEPARATORS.search(text)
    shown = text if bare else repr(text)
    if len(shown) > _SHOWN_KEY:
        shown = shown[:_SHOWN_KEY] + "\u2026"
    return shown


def _find_servers(
    payload: Mapping[str, Any],
) -> tuple[Mapping[str, Any], Mapping[str, Any]] | None:
    """Locate the server map and any declared inputs, whatever the dialect.

    All three keys are checked rather than the first match, because a Codex
    config that also contains ``mcpServers`` under a profile section should not
    be read as the top-level server list.
    """
    inputs: Mapping[str, Any] = {}
    if isinstance(payload.get("inputs"), list):
        inputs = {
            _text(item.get("id"), "inputs"): item
            for item in payload["inputs"]
            if isinstance(item, Mapping) and item.get("id")
        }
    for key in ("mcpServers", "mcp_servers", "servers"):
        value = payload.get(key)
        if isinstance(value, Mapping) and value:
            # A server entry is an object; a profile table is a table of
            # objects. One level of nesting is unwrapped so that
            # ``mcp_servers.<profile>.<name>`` is still readable.
            if all(isinstance(item, Mapping) for item in value.values()) and not any(
                _looks_like_server(item) for item in value.values()
            ):
                nested: dict[str, Any] = {}
                for group in value.values():
                    for name, entry in group.items():
                        nested[str(name)] = entry
                return nested, inputs
            return value, inputs
    return None


def _looks_like_server(candidate: Mapping[str, Any]) -> bool:
    """Whether an object has any of the keys a server entry uses."""
    return any(key in candidate for key in ("command", "url", "type", "transport", "serverUrl"))


def _draft(
    name: str,
    entry: Mapping[str, Any],
    *,
    declared_inputs: Mapping[str, Any],
) -> ImportDraft:
    """Build one draft, refusing an entry that names no transport at all."""
    warnings: list[str] = []
    url = _first_string(entry, "url", "serverUrl", "endpoint", "httpUrl")
    command = _first_string(entry, "command")
    declared_type = (_first_string(entry, "type", "transport") or "").lower()

    if url:
        if "sse" in declared_type:
            raise ImportError_(
                "the entry declares the HTTP+SSE transport of MCP 2024-11-05, which this "
                "platform does not support; give the server's Streamable HTTP address instead"
            )
        if declared_type in ("stdio", "command"):
            raise ImportError_("the entry declares stdio but gives a URL")
        headers, secrets, auth_kind, header_auth, header_warnings = _headers(
            name, entry, declared_inputs
        )
        warnings.extend(header_warnings)
        if not headers and any(key in entry for key in ("headers",)):
            warnings.append("the entry declares headers but none could be read")
        return ImportDraft(
            label=name,
            transport=Transport.STREAMABLE_HTTP,
            location="remote",
            url=url,
            headers=headers,
            auth_kind=auth_kind,
            header_auth=header_auth,
            secrets=secrets,
            warnings=tuple(warnings),
        )

    if command:
        if declared_type in ("http", "sse", "streamable-http") and not url:
            # The entry says HTTP and gives a command. Guessing which half is
            # right would run the wrong thing, so it is reported instead.
            raise ImportError_(f"the entry declares {declared_type!r} but gives no url to reach")
        args = tuple(_string_list(entry.get("args"), "args"))
        env, env_secrets, env_warnings = _env(entry, declared_inputs)
        warnings.extend(env_warnings)
        paths = _paths(args)
        if paths:
            warnings.append(
                "this server's arguments name paths on your computer, which a chat cannot reach"
            )
        try:
            launch = LaunchSpec(command=command, args=args, env=env)
        except InvalidEnvironmentName as exc:
            # An environment variable named "" or "A=B" starts no process. The
            # spec's reason repeats the name whole, so the name is shown as a
            # refusal shows a key.
            raise ImportError_(
                f"invalid environment variable name: {_shown_key(exc.name)}"
            ) from exc
        except ValueError as exc:
            # The rest of what no process can be started with.
            raise ImportError_(str(exc)) from exc
        runner = command.rsplit("/", 1)[-1].lower()
        ecosystem = _PACKAGE_RUNNERS.get(runner)
        return ImportDraft(
            label=name,
            transport=Transport.STDIO,
            # A command runs where the agent runs: in each chat's sandbox.
            location="sandbox",
            launch=launch,
            # Its keys are environment values, sealed with the launch, not a
            # header the platform sends: there is nothing to sign in to.
            auth_kind=AuthKind.NONE,
            secrets=env_secrets,
            paths=paths,
            package_runner=runner if ecosystem else None,
            package_ecosystem=ecosystem,
            warnings=tuple(warnings),
        )

    raise ImportError_("the entry names neither a URL nor a command")


def _text(value: Any, where: str) -> str:
    """A pasted value written out as text, refusing a number too long to write out.

    TOML reads a hexadecimal, octal or binary integer of any length, but Python
    writes out no integer of more than 4,300 decimal digits: ``str()`` raises
    ``ValueError`` instead, for the number and for anything that holds it.
    """
    try:
        return str(value)
    except ValueError as exc:
        raise ImportError_(f"a number in {where} is too long to read") from exc


def _first_string(entry: Mapping[str, Any], *keys: str) -> str | None:
    """The first non-empty string among ``keys``."""
    for key in keys:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _string_list(raw: Any, field_name: str) -> list[str]:
    """Coerce a JSON array of scalars into strings, refusing other shapes."""
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw]
    if not isinstance(raw, Sequence):
        raise ImportError_(f"{field_name} must be a list")
    values: list[str] = []
    for item in raw:
        if isinstance(item, (str, int, float)):
            values.append(_text(item, field_name))
        else:
            raise ImportError_(f"{field_name} must contain only strings")
    return values


def _headers(
    name: str,
    entry: Mapping[str, Any],
    declared_inputs: Mapping[str, Any],
) -> tuple[dict[str, str], tuple[ImportSecret, ...], AuthKind, HeaderAuth, list[str]]:
    """Read an HTTP entry's headers, separating secrets from ordinary values."""
    raw = entry.get("headers")
    warnings: list[str] = []
    headers: dict[str, str] = {}
    secrets: list[ImportSecret] = []
    if isinstance(raw, Mapping):
        for header_name, value in raw.items():
            text = _resolve_value(_text(value, "headers"), declared_inputs, warnings)
            if text is None:
                secrets.append(ImportSecret(name=str(header_name), target="header", value=None))
                continue
            if _is_secret_name(str(header_name)):
                secrets.append(
                    ImportSecret(name=str(header_name), target="header", value=text, literal=True)
                )
            headers[str(header_name)] = text
    elif raw is not None:
        raise ImportError_("headers must be an object")
    if not secrets:
        return headers, (), AuthKind.NONE, HeaderAuth(), warnings

    header_name = secrets[0].name
    scheme = ""
    if (
        header_name.lower() == "authorization"
        and secrets[0].value is None
        and isinstance(raw, Mapping)
    ):
        prefix, _, remainder = _text(raw.get(header_name, ""), "headers").partition(" ")
        if remainder and prefix.lower() in _AUTH_SCHEMES:
            scheme = prefix
    if header_name.lower() == "authorization" and secrets[0].value:
        # ``Bearer ghp_x`` is split so the scheme is configuration and the
        # value is the secret. Storing the pair as one blob would make the
        # header impossible to rebuild after a refresh, and would leave the
        # scheme looking like part of the credential.
        prefix, _, remainder = secrets[0].value.partition(" ")
        if remainder and prefix.lower() in _AUTH_SCHEMES:
            scheme = prefix
            headers[header_name] = remainder
            secrets = [
                ImportSecret(name=header_name, target="header", value=remainder, literal=True)
            ]
    return (
        headers,
        tuple(secrets),
        AuthKind.STATIC,
        HeaderAuth(header_name=header_name, scheme=scheme),
        warnings,
    )


def _env(
    entry: Mapping[str, Any],
    declared_inputs: Mapping[str, Any],
) -> tuple[dict[str, str], tuple[ImportSecret, ...], list[str]]:
    """Read a stdio entry's environment, turning values into secret references."""
    raw = entry.get("env")
    warnings: list[str] = []
    env: dict[str, str] = {}
    secrets: list[ImportSecret] = []
    if raw is None:
        return env, (), warnings
    if not isinstance(raw, Mapping):
        raise ImportError_("env must be an object")
    for key, value in raw.items():
        text = _resolve_value(_text(value, "env"), declared_inputs, warnings)
        if text is None:
            secrets.append(ImportSecret(name=str(key), target="env", value=None))
            env[str(key)] = f"secret://{key}"
            continue
        if _is_secret_name(str(key)):
            secrets.append(ImportSecret(name=str(key), target="env", value=text, literal=True))
            # The value never lands in the launch spec: the spec carries a
            # reference the worker resolves, so an imported literal is stored
            # encrypted rather than copied into a config document.
            env[str(key)] = f"secret://{key}"
        else:
            env[str(key)] = text
    return env, tuple(secrets), warnings


def _resolve_value(
    raw: str,
    declared_inputs: Mapping[str, Any],
    warnings: list[str],
) -> str | None:
    """Resolve a ``${...}`` reference, or report that the user must supply it."""
    match = _ENV_REFERENCE.search(raw)
    if not match:
        return raw
    reference = match.group(1) or match.group(2)
    if reference in declared_inputs:
        declared = declared_inputs[reference]
        if isinstance(declared.get("value"), str):
            return raw.replace(match.group(0), str(declared["value"]))
        warnings.append(f"{reference} is a value this configuration expected you to enter")
        return None
    warnings.append(f"{reference} is read from the environment; provide it here")
    return None


def _is_secret_name(name: str) -> bool:
    """Whether a header or variable name reads as carrying a secret."""
    return bool(_SECRET_NAME.search(name))


def _paths(args: Iterable[str]) -> tuple[str, ...]:
    """Local paths an argument vector names, to warn that a chat cannot reach them."""
    found: list[str] = []
    pending_flag = False
    for arg in args:
        if pending_flag:
            if _PATH_LIKE.match(arg):
                found.append(arg)
            pending_flag = False
            continue
        if arg in _PATH_FLAGS:
            pending_flag = True
            continue
        for flag in _PATH_FLAGS:
            prefix = f"{flag}="
            if arg.startswith(prefix) and _PATH_LIKE.match(arg[len(prefix) :]):
                found.append(arg[len(prefix) :])
        if _PATH_LIKE.match(arg):
            found.append(arg)
    seen: dict[str, None] = {}
    for path in found:
        seen.setdefault(path, None)
    return tuple(seen)


__all__ = [
    "ImportDraft",
    "ImportError_",
    "ImportResult",
    "ImportSecret",
    "parse_import",
]
