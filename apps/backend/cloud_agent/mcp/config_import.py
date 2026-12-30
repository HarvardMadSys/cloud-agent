"""Turning a pasted MCP configuration into connection drafts, without running it.

Three dialects are recognised: ``mcpServers`` (Claude Code, Claude Desktop,
Cursor), ``servers`` with ``inputs`` (VS Code) and ``mcp_servers`` in TOML
(Codex). Nothing here talks to a network, spawns a process, or reads a file.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from cloud_agent.mcp.launch import plain_args
from cloud_agent.mcp.models import (
    MAX_LABEL_CHARS,
    AuthKind,
    HeaderAuth,
    InvalidEnvironmentName,
    LaunchSpec,
    Transport,
)
from cloud_agent_shared.sandbox_mcp import (
    ENV_NAME_PATTERN,
    ENV_REFERENCE,
    NPM_CREDENTIAL_PATTERN,
    SECRET_PREFIX,
)
from cloud_agent_shared.secret_redaction import MIN_SECRET_CHARS
from cloud_agent_shared.storable_text import storable_text

_SECRET_NAME = re.compile(
    r"authorization|authentication|\bauth\b|token|secret|key|password|passwd|credential"
    r"|(?:^|[^A-Za-z0-9])pat(?:$|[^A-Za-z0-9])|cookie",
    re.I,
)
#: Names that may be a credential's: a value long enough to be sealed is.
_MAYBE_SECRET_NAME = re.compile(
    r"passphrase|^pass$|[^A-Za-z0-9](?:pass|pwd)(?:$|[^A-Za-z0-9])"
    r"|(?:^|[^A-Za-z0-9])auth(?:$|_(?:header|value|string)$)",
    re.I,
)
#: A value that carries a credential whatever its name: an ``Authorization`` value, an address with
#: a password in it, or a key given by its name, as in a JSON object of headers.
_CREDENTIAL_VALUE = re.compile(
    r"^\s*(?:authorization:\s*)?(?:bearer|basic)\s+\S+\s*$"
    # Not a plain word, as in "basic authentication".
    r"|\b(?:bearer|basic)(?:\s|%20|\+)\s{0,9}"
    r"(?!(?-i:[a-z]{1,19})(?![\w.~+/=%-]))[A-Za-z0-9._~+/=%-]{8}"
    r"|://[^\s/?#@:]*:[^\s/?#@]+@"
    r"|(?:api[-_]?key|token|secret|password)[\"']?\s{0,9}[:=]\s{0,9}[\"']?[^\s\"']{8}",
    re.I,
)
#: The words of a name, and those with "key" or "token" in them that name no credential.
_NAME_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_ORDINARY_WORDS = frozenset({"keyboard", "keycloak", "keyword", "keywords", "monkey", "tokenizer"})
#: With a number as the value, these make the name a count or a limit, such as ``MAX_TOKENS``.
_COUNT_WORDS = frozenset(
    {
        "budget",
        "count",
        "expiry",
        "length",
        "limit",
        "max",
        "maximum",
        "min",
        "minimum",
        "num",
        "per",
        "size",
        "timeout",
        "ttl",
    }
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?[km]?")
#: And with 0 or 1, these a switch.
_SWITCH_WORDS = frozenset(
    {"allow", "disable", "disabled", "enable", "enabled", "require", "required", "use"}
)
#: How an editor or a CLI names the folder it has open, which in a chat is the workspace.
_WORKSPACE_REFERENCE = re.compile(
    r"\$\{(?:workspaceFolder(?::[^{}]+)?|workspaceRoot|CLAUDE_PROJECT_DIR(?::-[^{}]*)?)\}"
)
_WORKSPACE = "/workspace"
_IN_WORKSPACE = re.compile(r"(?:^|=)/workspace(?:/|$)")
#: Without braces, only a word of its own is a reference: inside one, ``$`` is part of the value.
_ENV_REFERENCE = re.compile(
    r"\$\{(?:input:([^{}]+)|(?:env:)?([A-Za-z_][A-Za-z0-9_]*))\}"
    r"|(?<!\S)\$([A-Za-z_][A-Za-z0-9_]*)(?!\S)"
)
#: The references that a url, a command or an argument may hold; a bare ``$NAME`` is text there.
_PLAIN_REFERENCE = re.compile(r"\$\{(?:(env|input):([^{}]+)|[A-Za-z_][A-Za-z0-9_]*)\}")
_PATH_LIKE = re.compile(r"^(/|~[/\\]|[A-Za-z]:[\\/])")
#: A path of two parts or more, which under a name such as ``PROJECT_PWD`` is no password.
_FOLDER = re.compile(r"^(?:~|[A-Za-z]:)?[/\\][\w.-]+[/\\]")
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
    #: Whether what the user is to give is a key by its input's or its reference's name.
    is_key: bool = False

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
    #: Why its package could not be pinned to one release, which a sandbox needs.
    unpinned: str | None = None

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


def parse_import(text: str) -> ImportResult:
    """Parse pasted configuration, as JSON, then as TOML."""
    if len(text) > _MAX_PASTE:
        raise ImportError_(
            f"that configuration is longer than {_MAX_PASTE:,} characters; "
            "paste only the part that lists the MCP servers"
        )
    try:
        # json.loads refuses a byte-order mark.
        return _read(text.removeprefix("\ufeff"))
    except RecursionError as exc:
        # json.loads, tomllib and str() recurse once per nested level.
        raise ImportError_("that configuration is nested too deeply to read") from exc


def _read(text: str) -> ImportResult:
    payload: Any
    errors: dict[str, ValueError] = {}
    for candidate in ("json", "toml"):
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
        return _from_mapping(payload)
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


def _from_mapping(payload: Any) -> ImportResult:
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
    return ImportResult(drafts=tuple(drafts.values()), rejected=tuple(rejected))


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
    entry = _with_codex_keys(entry)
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
        pasted_env = entry["env"] if isinstance(entry.get("env"), Mapping) else {}
        own = [name for name, value in pasted_env.items() if value not in ("", None)]
        args = tuple(
            _filled(_in_workspace(arg), "args", declared_inputs, warnings, own=own)
            for arg in _string_list(entry.get("args"), "args")
        )
        runner = command.rsplit("/", 1)[-1].lower()
        args = plain_args(runner, args)
        env, env_secrets, env_warnings = _env(entry, declared_inputs)
        warnings.extend(env_warnings)
        args = _with_own_values(command, args, env)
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


def _with_codex_keys(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    """Say what Codex writes in keys of its own as ``headers`` and ``env``, as the others do.

    A name of a variable on the user's computer becomes a ``${...}`` reference to it.
    """
    headers = dict(_codex_table(entry, "http_headers"))
    for header, variable in _codex_table(entry, "env_http_headers").items():
        name = _text(variable, "env_http_headers")
        headers[header] = f"${{{name}}}" if name else ""
    if token := _first_string(entry, "bearer_token_env_var"):
        headers["Authorization"] = f"Bearer ${{{token}}}"

    env: dict[str, str] = {}
    forwarded = entry.get("env_vars")
    for item in forwarded if isinstance(forwarded, list) else ():
        variable = item.get("name") if isinstance(item, Mapping) else item
        if isinstance(variable, str) and variable:
            env[variable] = f"${{{variable}}}"

    merged = dict(entry)
    for key, extra in (("headers", headers), ("env", env)):
        own = entry.get(key)
        if extra and (own is None or isinstance(own, Mapping)):
            merged[key] = {**extra, **(own or {})}
    return merged


def _codex_table(entry: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    raw = entry.get(key)
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ImportError_(f"{key} must be an object")
    return raw


def _text(value: Any, where: str) -> str:
    """A pasted value as text; ``str()`` refuses an integer of more than 4,300 digits."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    try:
        text = str(value)
    except ValueError as exc:
        raise ImportError_(f"a number in {where} is too long to read") from exc
    if isinstance(value, (Mapping, list)):
        raise ImportError_(
            f"a value in {where} is an object or a list; write it as text, in quotation marks"
        )
    return text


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
            if text is None or _lacks_secret(str(header_name), text, warnings, kept_prefix=prefix):
                secrets.append(ImportSecret(name=str(header_name), target="header", value=None))
                continue
            if _SECRET_NAME.search(str(header_name)) or _CREDENTIAL_VALUE.search(text):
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
        if not remainder.strip() or _ENV_REFERENCE.fullmatch(remainder.strip()):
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
        pasted = _in_workspace(_text(value, "env"))
        text = _resolve_value(str(key), pasted, declared_inputs, warnings)
        if text is None or _is_key(str(key), text):
            if text is not None and _lacks_secret(str(key), text, warnings):
                text = None
            secrets.append(
                ImportSecret(
                    name=str(key),
                    target="env",
                    value=text,
                    is_key=_asks_for_key(pasted, declared_inputs),
                )
            )
            # The spec carries a reference, so the literal is stored encrypted.
            env[str(key)] = f"secret://{key}"
        else:
            env[str(key)] = text
            if _SECRET_NAME.search(str(key)):
                warnings.append(f"{key} is stored as a plain setting, not as a key")
    return env, tuple(secrets), warnings


def is_plain_setting(name: str, value: str) -> bool:
    """Whether a value too short to be sealed is a setting such as ``MAX_TOKENS``, not a key.

    A key that short is refused, as it could not be masked in the chat's output, so a name with
    any word for a credential is a key's unless the value shows that it counts or switches.
    """
    value = value.strip().lower()
    if not value or len(value) >= MIN_SECRET_CHARS:
        return False
    words = [word.lower() for word in _NAME_WORDS.findall(name)]
    if value in {"true", "false"} or (value in {"0", "1"} and not _SWITCH_WORDS.isdisjoint(words)):
        return True
    if _NUMBER.fullmatch(value) and not _COUNT_WORDS.isdisjoint(words):
        return True
    return not _names_a_credential("_".join(w for w in words if w not in _ORDINARY_WORDS))


def _names_a_credential(name: str) -> bool:
    return bool(_SECRET_NAME.search(name) or _MAYBE_SECRET_NAME.search(name))


def _is_key(name: str, value: str) -> bool:
    """Whether a pasted ``env`` value is stored as a key.

    A short value is one only under a name that says so: the server is refused for it.
    """
    if len(value.strip()) < MIN_SECRET_CHARS:
        return bool(_SECRET_NAME.search(name)) and not is_plain_setting(name, value)
    if _SECRET_NAME.search(name) or _CREDENTIAL_VALUE.search(value):
        return True
    return bool(_MAYBE_SECRET_NAME.search(name)) and not _FOLDER.match(value)


def _lacks_secret(name: str, text: str, warnings: list[str], *, kept_prefix: str = "") -> bool:
    """Whether a secret's name has no secret, as in a template: nothing, or only its scheme."""
    pasted = text.strip()
    if pasted and pasted.lower() not in _AUTH_SCHEMES:
        return False
    words = [word.lower() for word in _NAME_WORDS.findall(name)]
    # ``KEYCLOAK_URL`` or ``MAX_TOKENS`` may be left empty: asking would hold up the whole paste.
    if not pasted and not _COUNT_WORDS.isdisjoint(words):
        return False
    if not _SECRET_NAME.search("_".join(w for w in words if w not in _ORDINARY_WORDS)):
        return False
    if pasted and not kept_prefix:
        # What the user enters is stored as the whole value, without this scheme.
        warnings.append(
            f"{name} has only {pasted!r}; enter the whole value of {name}, not only what follows"
        )
    return True


def _asks_for_key(raw: str, declared_inputs: Mapping[str, Any]) -> bool:
    """Whether what the user is to enter for ``raw`` is a key by what the paste says of it."""
    names = [match[1] or match[2] or match[3] for match in _ENV_REFERENCE.finditer(raw)]
    return any(
        declared_inputs.get(name, {}).get("password") or _names_a_credential(name) for name in names
    )


def _in_workspace(text: str) -> str:
    return _WORKSPACE_REFERENCE.sub(_WORKSPACE, text)


def _with_own_values(command: str, args: Iterable[str], env: Mapping[str, str]) -> tuple[str, ...]:
    """The arguments, with each ``${NAME}`` that the server's own ``env`` gives a readable value.

    An empty value gives none, and the name is filled from the chat's environment, as one that
    ``env`` does not set.
    """
    own = {
        f"${{{name}}}": value
        for name, value in env.items()
        if value and not value.startswith(SECRET_PREFIX)
    }
    return tuple(
        arg
        if command == "npx" and re.fullmatch(NPM_CREDENTIAL_PATTERN, arg)
        else ENV_REFERENCE.sub(lambda match: own.get(match[0], match[0]), arg)
        for arg in args
    )


def _split_scheme(name: str, value: str) -> tuple[str, str]:
    """An ``Authorization`` header's scheme and credential; any other header's value whole."""
    prefix, _, remainder = value.partition(" ")
    if name.lower() == "authorization" and prefix.lower() in _AUTH_SCHEMES:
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


def _filled(
    text: str,
    where: str,
    declared_inputs: Mapping[str, Any],
    warnings: list[str],
    *,
    own: Container[str] = (),
) -> str:
    """A url, command or argument with its references filled, or refused where nothing fills them.

    All three are stored readable, so none may take a secret. Of the three the host fills only
    arguments, where it reads ``${NAME}`` from the chat's environment, so ``${env:NAME}`` is
    written that way there. A name in ``own`` is one that the server's ``env`` sets.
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
        if name not in own and warning not in warnings:
            warnings.append(warning)
        return f"${{{name}}}"

    return _PLAIN_REFERENCE.sub(value, text)


def _paths(args: Iterable[str]) -> tuple[str, ...]:
    """Local paths an argument vector names, to warn that a chat cannot reach them."""
    args = [arg for arg in args if not _IN_WORKSPACE.search(arg)]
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
