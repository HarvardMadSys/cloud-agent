"""Turning a pasted MCP configuration into connection drafts, without running it.

Three dialects are recognised: ``mcpServers`` (Claude Code, Claude Desktop,
Cursor), ``servers`` with ``inputs`` (VS Code) and ``mcp_servers`` in TOML
(Codex). Nothing here talks to a network, spawns a process, or reads a file.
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
from cloud_agent_shared.sandbox_mcp import ENV_NAME_PATTERN
from cloud_agent_shared.storable_text import storable_text

_SECRET_NAME = re.compile(
    r"authorization|authentication|\bauth\b|token|secret|key|password|passwd|credential"
    r"|(?:^|[^A-Za-z0-9])pat(?:$|[^A-Za-z0-9])|cookie",
    re.I,
)
#: Without braces, only a word of its own is a reference: inside one, ``$`` is part of the value.
_ENV_REFERENCE = re.compile(
    r"\$\{(?:input:([^{}]+)|(?:env:)?([A-Za-z_][A-Za-z0-9_]*))\}"
    r"|(?<!\S)\$([A-Za-z_][A-Za-z0-9_]*)(?!\S)"
)
#: The references that a url, a command or an argument may hold; a bare ``$NAME`` is text there.
_PLAIN_REFERENCE = re.compile(r"\$\{(?:(env|input):([^{}]+)|[A-Za-z_][A-Za-z0-9_]*)\}")
_PATH_LIKE = re.compile(r"^(/|~[/\\]|[A-Za-z]:[\\/])")
_PATH_FLAGS = frozenset({"--directory", "--cwd", "--root", "--workspace", "--path"})

#: Schemes split off a pasted ``Authorization`` value; anything else stays one opaque value.
_AUTH_SCHEMES = frozenset({"bearer", "token", "basic", "apikey", "key"})

#: Headers every request to a server carries, whatever its configuration says.
_SENT_ANYWAY = frozenset({"accept", "content-type"})

#: Runners whose first argument is an installable package, by its ecosystem.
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


#: In characters.
_MAX_PASTE = 65_536

#: Reading a dotted key costs tomllib the square of its parts, and a key never spans lines, so this
#: bounds every key.
_TOML_LINE_DOTS = 64


class ImportError_(ValueError):
    """Raised when pasted configuration cannot be read as an MCP config."""


class _CrowdedLine(ValueError):
    """A line of a TOML paste holds more dots than the import reads."""


@dataclass(frozen=True)
class ImportSecret:
    """One value the configuration carries, or (``value`` is ``None``) expects the user to give."""

    name: str
    target: Literal["env", "header"]
    value: str | None = None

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
    location: Literal["remote", "sandbox"]
    url: str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    launch: LaunchSpec | None = None
    auth_kind: AuthKind = AuthKind.NONE
    header_auth: HeaderAuth = field(default_factory=HeaderAuth)
    secrets: tuple[ImportSecret, ...] = ()
    #: Local paths the arguments name, which a chat's sandbox cannot reach. Shown, never mounted.
    paths: tuple[str, ...] = ()
    package_runner: str | None = None
    package_ecosystem: str | None = None
    warnings: tuple[str, ...] = ()

    def summary(self) -> dict[str, Any]:
        """Render the draft for the confirmation step, secrets masked."""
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
    #: Entries that could not be turned into a draft, each with the reason.
    rejected: tuple[tuple[str, str], ...] = ()
    dialect: str = "unknown"


def parse_import(text: str, *, format_hint: str | None = None) -> ImportResult:
    """Parse pasted configuration, as ``format_hint`` ("json" or "toml") or else as JSON, then TOML."""
    if len(text) > _MAX_PASTE:
        raise ImportError_(
            f"that configuration is longer than {_MAX_PASTE:,} characters; "
            "paste only the part that lists the MCP servers"
        )
    try:
        # json.loads refuses a byte-order mark.
        return _read(text.removeprefix("\ufeff"), kind=(format_hint or "").lower())
    except RecursionError as exc:
        # json.loads, tomllib and str() recurse once per nested level.
        raise ImportError_("that configuration is nested too deeply to read") from exc


def _read(text: str, *, kind: str) -> ImportResult:
    payload: Any
    errors: dict[str, ValueError] = {}
    for candidate in (kind,) if kind in ("json", "toml") else ("json", "toml"):
        try:
            payload = json.loads(text) if candidate == "json" else _toml(text)
        except _CrowdedLine as exc:
            if errors and _looks_like_json(text):
                # Broken JSON: what JSON says is the reason, not TOML's line.
                errors[candidate] = exc
                continue
            tried = "".join(f" ({name}: {error})" for name, error in errors.items())
            raise ImportError_(f"{exc}{tried}") from exc
        except ValueError as exc:
            errors[candidate] = exc
            continue
        return _from_mapping(payload, dialect=candidate)
    raise ImportError_(_unreadable(text, errors))


def _looks_like_json(text: str) -> bool:
    return text.lstrip().startswith("{")


#: Where ``tomllib`` says it stopped, at the end of its message.
_TOML_WHERE = re.compile(
    r"^(?P<what>.*) \((?:at line (?P<line>\d+), column (?P<column>\d+)|at end of document)\)$"
)


def _where_it_stopped(exc: ValueError) -> tuple[str, str]:
    if isinstance(exc, json.JSONDecodeError):
        return exc.msg, f"line {exc.lineno}, column {exc.colno}"
    found = _TOML_WHERE.match(str(exc))
    if found is None:
        return str(exc), ""
    if found["line"] is None:
        return found["what"], "the end"
    return found["what"], f"line {found['line']}, column {found['column']}"


def _unreadable(text: str, errors: dict[str, ValueError]) -> str:
    """Say why a paste could not be read, in the words of the one format it is evidently meant in."""
    meant = "json" if "json" in errors and (len(errors) == 1 or _looks_like_json(text)) else "toml"
    what, where = _where_it_stopped(errors[meant])
    stops = f"stops at {where}: {what}." if where else f"stops: {what}."
    if len(errors) == 1 or meant == "json":
        return f"This is not valid {meant.upper()}. It {stops}"
    return f"This is not valid JSON or TOML. Read as TOML, it {stops}"


def _toml(text: str) -> Any:
    r"""Decode TOML, refusing first a line with more dots than any key needs.

    Split at ``\
    `` alone: a quoted key may hold any other line break.
    """
    for number, line in enumerate(text.split("\n"), start=1):
        if line.count(".") > _TOML_LINE_DOTS:
            raise _CrowdedLine(
                f"line {number} holds more than {_TOML_LINE_DOTS} dots, more than the import "
                "reads in one line of TOML; split it across lines, for example one list item "
                "per line, or paste that server as JSON, which this limit does not apply to"
            )
    return tomllib.loads(text)


def _from_mapping(payload: Any, *, dialect: str) -> ImportResult:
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
        name = str(key).strip()
        if len(name) > MAX_LABEL_CHARS:
            rejected.append((name, f"the name should have at most {MAX_LABEL_CHARS} characters"))
            continue
        if not isinstance(raw, Mapping):
            rejected.append((name, "the entry is not an object"))
            continue
        if name in drafts:
            # A save names each draft's location and values by its name.
            rejected.append((name, "another server in this configuration has the same name"))
            continue
        try:
            drafts[name] = _draft(name, raw, declared_inputs=declared_inputs)
        except ImportError_ as exc:
            rejected.append((name, str(exc)))
    return ImportResult(drafts=tuple(drafts.values()), rejected=tuple(rejected), dialect=dialect)


#: Where a walk stands in a document: the key or index it took last, and the link it took that step
#: from.
_Link = tuple[str | int, Any] | None

#: Characters of one key a refusal shows, and steps of a location it shows from each end.
_SHOWN_KEY = 64
_SHOWN_STEPS = 8

#: What makes a key ambiguous to show bare.
_SEPARATORS = re.compile(r"[.\[\]'\"\u2026]")


def _refuse_unstorable(payload: Mapping[str, Any]) -> None:
    """Refuse a document holding NUL or a surrogate code point, which Postgres cannot store.

    The request body's own check cannot see them: in the paste they are still
    escapes. Values wait on the stack with a link, not their spelled-out location,
    which would cost the document's width times its keys' length.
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
    what = "a NUL character" if "\x00" in text else "half of a surrogate pair"
    raise ImportError_(f"{_location(at)} holds {what}, which cannot be saved")


def _location(at: _Link) -> str:
    """Spell out where a walk stands, top first and cut short: ``mcpServers.wiki.args[2]``."""
    steps: list[str] = []
    while at is not None:
        key, at = at
        steps.append(f"[{key}]" if isinstance(key, int) else "." + _shown_key(key))
    steps.reverse()
    if len(steps) > 2 * _SHOWN_STEPS:
        steps[_SHOWN_STEPS:-_SHOWN_STEPS] = ["\u2026"]
    return "".join(steps).removeprefix(".")


def _shown_key(key: str) -> str:
    """One key as a refusal shows it: storable, quoted when bare is unclear, and cut short."""
    text = storable_text(key)
    bare = bool(text.strip()) and text.isprintable() and not _SEPARATORS.search(text)
    shown = text if bare else repr(text)
    if len(shown) > _SHOWN_KEY:
        shown = shown[:_SHOWN_KEY] + "\u2026"
    return shown


def _find_servers(
    payload: Mapping[str, Any],
) -> tuple[Mapping[str, Any], Mapping[str, Any]] | None:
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
            # Unwrap one level, so ``mcp_servers.<profile>.<name>`` is readable.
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
    return any(key in candidate for key in ("command", "url", "type", "transport", "serverUrl"))


def _draft(
    name: str,
    entry: Mapping[str, Any],
    *,
    declared_inputs: Mapping[str, Any],
) -> ImportDraft:
    warnings: list[str] = []
    entry = _with_codex_keys(entry)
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
        url = _filled(url, "url", declared_inputs, warnings)
        headers, secrets, auth_kind, header_auth, header_warnings = _headers(
            name, entry, declared_inputs
        )
        warnings.extend(header_warnings)
        _refuse_lost_headers(entry.get("headers") or {}, kept=header_auth if secrets else None)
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
        if declared_type in ("http", "sse", "streamable-http"):
            # Guessing which half is right would run the wrong thing.
            raise ImportError_(f"the entry declares {declared_type!r} but gives no url to reach")
        command = _filled(command, "command", declared_inputs, warnings)
        args = tuple(
            _filled(arg, "args", declared_inputs, warnings)
            for arg in _string_list(entry.get("args"), "args")
        )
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
            # Shown short: the spec's reason repeats the whole name.
            raise ImportError_(
                f"invalid environment variable name: {_shown_key(exc.name)}"
            ) from exc
        except ValueError as exc:
            raise ImportError_(str(exc)) from exc
        runner = command.rsplit("/", 1)[-1].lower()
        ecosystem = _PACKAGE_RUNNERS.get(runner)
        return ImportDraft(
            label=name,
            transport=Transport.STDIO,
            location="sandbox",
            launch=launch,
            auth_kind=AuthKind.NONE,
            secrets=env_secrets,
            paths=paths,
            package_runner=runner if ecosystem else None,
            package_ecosystem=ecosystem,
            warnings=tuple(warnings),
        )

    raise ImportError_("the entry names neither a URL nor a command")


_VARIABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _with_codex_keys(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    """Fold the keys only Codex writes into ``headers`` and ``env``, as references to fill in.

    ``bearer_token_env_var`` and ``env_http_headers`` name variables whose values go in a header,
    ``http_headers`` holds fixed headers, and ``env_vars`` names variables a program is given.
    """
    codex_keys = ("bearer_token_env_var", "http_headers", "env_http_headers", "env_vars")
    if not any(entry.get(key) is not None for key in codex_keys):
        return entry
    headers = _mapping(entry.get("headers"), "headers")
    env = _mapping(entry.get("env"), "env")
    added: dict[str, str] = {}
    token = entry.get("bearer_token_env_var")
    if token is not None:
        added["Authorization"] = f"Bearer ${{{_variable(token, 'bearer_token_env_var')}}}"
    for header_name, value in _mapping(entry.get("http_headers"), "http_headers").items():
        added[str(header_name)] = _text(value, "http_headers")
    for header_name, value in _mapping(entry.get("env_http_headers"), "env_http_headers").items():
        added[str(header_name)] = f"${{{_variable(value, 'env_http_headers')}}}"
    taken = {str(header_name).lower() for header_name in headers}
    for header_name, value in added.items():
        if header_name.lower() in taken:
            raise ImportError_(f"the entry gives the header {_shown_key(header_name)} twice")
        taken.add(header_name.lower())
        headers[header_name] = value
    for variable in _string_list(entry.get("env_vars"), "env_vars"):
        env.setdefault(_variable(variable, "env_vars"), f"${{{variable}}}")
    return {**entry, "headers": headers or None, "env": env or None}


def _mapping(raw: Any, field_name: str) -> dict[Any, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ImportError_(f"{field_name} must be an object")
    return dict(raw)


def _variable(raw: Any, field_name: str) -> str:
    """The name of an environment variable a Codex key gives, refused when it cannot be one."""
    if not isinstance(raw, str) or not _VARIABLE_NAME.fullmatch(raw):
        shown = _shown_key(raw) if isinstance(raw, str) else "a value that is not text"
        raise ImportError_(f"{field_name} names {shown}, which is not an environment variable")
    return raw


def _refuse_lost_headers(declared: Mapping[str, Any], *, kept: HeaderAuth | None) -> None:
    """Refuse an entry with a header that neither its connection keeps nor every request sends."""
    lost = [
        _shown_key(name)
        for name in declared
        if name.lower() not in _SENT_ANYWAY and (kept is None or name != kept.header_name)
    ]
    if lost:
        raise ImportError_(
            "an imported server keeps only one header, the one that carries its key or token; "
            f"this entry would lose {', '.join(lost)}"
        )


def _text(value: Any, where: str) -> str:
    """A pasted value as text; ``str()`` refuses an integer of more than 4,300 digits."""
    try:
        return str(value)
    except ValueError as exc:
        raise ImportError_(f"a number in {where} is too long to read") from exc


def _first_string(entry: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _string_list(raw: Any, field_name: str) -> list[str]:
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
    raw = entry.get("headers")
    warnings: list[str] = []
    headers: dict[str, str] = {}
    secrets: list[ImportSecret] = []
    if isinstance(raw, Mapping):
        for header_name, value in raw.items():
            pasted = _text(value, "headers")
            prefix, _ = _split_scheme(str(header_name), pasted)
            text = _resolve_value(
                str(header_name), pasted, declared_inputs, warnings, kept_prefix=prefix
            )
            if text is None:
                secrets.append(ImportSecret(name=str(header_name), target="header", value=None))
                continue
            if _SECRET_NAME.search(str(header_name)):
                secrets.append(ImportSecret(name=str(header_name), target="header", value=text))
            headers[str(header_name)] = text
    elif raw is not None:
        raise ImportError_("headers must be an object")
    if not secrets:
        return headers, (), AuthKind.NONE, HeaderAuth(), warnings

    header_name = secrets[0].name
    scheme = ""
    if secrets[0].value is None and isinstance(raw, Mapping):
        prefix, remainder = _split_scheme(header_name, _text(raw.get(header_name, ""), "headers"))
        if _ENV_REFERENCE.fullmatch(remainder.strip()):
            scheme = prefix
    elif secrets[0].value:
        scheme, remainder = _split_scheme(header_name, secrets[0].value)
        if scheme:
            headers[header_name] = remainder
            secrets = [ImportSecret(name=header_name, target="header", value=remainder)]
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
    """Read a stdio entry's environment, turning secret values into ``secret://`` references."""
    raw = entry.get("env")
    warnings: list[str] = []
    env: dict[str, str] = {}
    secrets: list[ImportSecret] = []
    if raw is None:
        return env, (), warnings
    if not isinstance(raw, Mapping):
        raise ImportError_("env must be an object")
    for key, value in raw.items():
        text = _resolve_value(str(key), _text(value, "env"), declared_inputs, warnings)
        if text is None or _SECRET_NAME.search(str(key)):
            secrets.append(ImportSecret(name=str(key), target="env", value=text))
            # The spec carries a reference, so the literal is stored encrypted.
            env[str(key)] = f"secret://{key}"
        else:
            env[str(key)] = text
    return env, tuple(secrets), warnings


def _split_scheme(name: str, value: str) -> tuple[str, str]:
    """An ``Authorization`` header's scheme and credential; any other header's value whole."""
    prefix, _, remainder = value.partition(" ")
    if name.lower() == "authorization" and remainder and prefix.lower() in _AUTH_SCHEMES:
        return prefix, remainder
    return "", value


def _resolve_value(
    name: str,
    raw: str,
    declared_inputs: Mapping[str, Any],
    warnings: list[str],
    *,
    kept_prefix: str = "",
) -> str | None:
    """Resolve every ``${...}`` reference, or ``None`` when the user must supply the value."""
    missing: list[str] = []

    def fill(match: re.Match[str]) -> str:
        reference = match[1] or match[2] or match[3]
        declared = declared_inputs.get(reference, {}).get("value")
        if isinstance(declared, str):
            return declared
        missing.append(reference)
        return match.group(0)

    text = _ENV_REFERENCE.sub(fill, raw)
    if not missing:
        return text
    if not _ENV_REFERENCE.fullmatch(raw.removeprefix(kept_prefix).strip()):
        # What the user enters is stored as the whole value, after ``kept_prefix`` alone.
        warnings.append(
            f"{name} needs {', '.join(dict.fromkeys(missing))} from you; "
            f"enter the whole value of {name}, not only that part"
        )
    elif missing[0] in declared_inputs:
        warnings.append(f"{missing[0]} is a value this configuration expected you to enter")
    else:
        warnings.append(f"{missing[0]} is read from the environment; provide it here")
    return None


def _filled(text: str, where: str, declared_inputs: Mapping[str, Any], warnings: list[str]) -> str:
    """A url, command or argument with its references filled, or refused where nothing fills them.

    All three are stored readable, so none may take a secret. Of the three the host fills only
    arguments, where it reads ``${NAME}`` from the chat's environment, so ``${env:NAME}`` is
    written that way there.
    """

    def value(match: re.Match[str]) -> str:
        kind, name = match.groups()
        shown = _shown_key(match[0])
        if kind == "input":
            declared = declared_inputs.get(name, {})
            if declared.get("password") or _SECRET_NAME.search(name):
                raise ImportError_(
                    f"{where} takes the secret {shown}, but would store it unencrypted; "
                    "pass it in a header or an environment variable"
                )
            if isinstance(declared.get("value"), str):
                return str(declared["value"])
            raise ImportError_(
                f"{where} refers to {shown}, which has no value here; write the value in its place"
            )
        if where != "args" or (kind and not re.fullmatch(ENV_NAME_PATTERN, name)):
            raise ImportError_(
                f"{where} refers to {shown}, which cannot be filled in; "
                "write the value in its place"
            )
        if kind is None:
            return match[0]
        warning = f"{name} is read from the chat's environment; set it there"
        if warning not in warnings:
            warnings.append(warning)
        return f"${{{name}}}"

    return _PLAIN_REFERENCE.sub(value, text)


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
    return tuple(dict.fromkeys(found))
