"""What an owner may save as an MCP connection, checked before anything is written.

A connection added by hand, imported or edited passes the same checks here. Secrets are
write-only: a static credential is encrypted and keeps a two-and-two hint, and a
program's keys (its launch's ``secret://NAME`` values) are sealed.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from enum import Enum
from typing import TYPE_CHECKING, Any

from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.mcp import config_import, launch, sandbox_servers as sandbox
from cloud_agent.mcp.launch import LaunchPlanError, check_launch, plain_args
from cloud_agent.mcp.models import (
    AuthKind,
    ConnectionStatus,
    ExecutionLocation,
    HeaderAuth,
    InvalidEnvironmentName,
    LaunchSpec,
    Transport,
)
from cloud_agent.mcp.net_policy import policy_from_environment
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.outbound.addresses import (
    EndpointRejected,
    validate_endpoint,
)
from cloud_agent_shared.sandbox_mcp import MAX_SECRET_BYTES

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.ports import McpConnectionRepository


def _invalid(message: str) -> Refused:
    return Refused("invalid", "invalid_request_error", message)


def _no_encryption_key() -> Unavailable:
    return Unavailable("server_error", "this deployment has no MCP encryption key configured")


def _parse[E: Enum](kind: type[E], value: str, what: str) -> E:
    try:
        return kind(value)
    except ValueError as exc:
        allowed = ", ".join(str(item.value) for item in kind)
        raise _invalid(f"unknown {what} {value!r}; use one of: {allowed}") from exc


def parse_transport(value: str) -> Transport:
    """Read a transport name."""
    return _parse(Transport, value, "transport")


def parse_location(value: str) -> ExecutionLocation:
    """Read an execution location name."""
    return _parse(ExecutionLocation, value, "run location")


def parse_auth_kind(value: str) -> AuthKind:
    """Read an authentication kind."""
    return _parse(AuthKind, value, "auth kind")


def build_auth(
    auth_kind: str, header_name: str | None, header_scheme: str | None
) -> tuple[AuthKind, dict[str, Any]]:
    """Validate an authentication choice and render its non-secret settings."""
    kind = parse_auth_kind(auth_kind)
    if kind is AuthKind.STATIC:
        name = (header_name or "Authorization").strip()
        scheme = (
            header_scheme
            if header_scheme is not None
            else ("Bearer" if name.lower() == "authorization" else "")
        ).strip()
        try:
            HeaderAuth(header_name=name, scheme=scheme).render("x")
        except EndpointRejected as exc:
            raise _invalid(str(exc)) from exc
        return kind, {"header_name": name, "scheme": scheme}
    return kind, {}


def validate_target(
    *,
    transport: Transport,
    location: ExecutionLocation,
    url: str | None,
    launch: Mapping[str, Any] | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Check a connection's target and return its storable form."""
    if location is ExecutionLocation.REMOTE:
        if transport is Transport.STDIO:
            raise _invalid("a remote connection cannot use the stdio transport")
        if not url:
            raise _invalid("a remote connection needs a URL")
        try:
            # The policy the relay host dials under.
            endpoint = validate_endpoint(url, policy_from_environment())
        except EndpointRejected as exc:
            raise _invalid(str(exc)) from exc
        return endpoint.url, None

    if transport is not Transport.STDIO:
        raise _invalid("a local process needs the stdio transport")
    if not launch or not launch.get("command"):
        raise _invalid("a stdio connection needs a command")
    command, args, env, cwd = _launch_fields(launch)
    try:
        spec = LaunchSpec(command=command, args=plain_args(command, args), env=env, cwd=cwd)
        check_launch(spec)
    except InvalidEnvironmentName as exc:
        # Its reason repeats the name whole, so show it short.
        raise _invalid(f"invalid environment variable name: {_shown(exc.name)}") from exc
    except ValueError as exc:
        raise _invalid(str(exc)) from exc
    rendered: dict[str, Any] = {
        "command": spec.command,
        "args": list(spec.args),
        "env": dict(spec.env),
        "cwd": spec.cwd,
        # A launch sent back unchanged must equal the stored one (edited_launch_spec).
        "mounts": [],
    }
    return None, rendered


_SHOWN_VALUE = 64


def _shown(value: Any) -> str:
    """A refused launch value as its refusal shows it: as JSON, short, never walked into."""
    if isinstance(value, Mapping):
        return "an object"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, str):
        text = json.dumps(value[:_SHOWN_VALUE], ensure_ascii=False)
        text = "".join(char if char.isprintable() else json.dumps(char)[1:-1] for char in text)
        return text if len(value) <= _SHOWN_VALUE else text[:-1] + "\u2026"
    text = json.dumps(value)
    return text if len(text) <= _SHOWN_VALUE else text[:_SHOWN_VALUE] + "\u2026"


def _launch_fields(
    launch: Mapping[str, Any],
) -> tuple[str, tuple[str, ...], dict[str, str], str | None]:
    """A submitted launch's command, arguments, environment and directory, as text."""
    command = launch["command"]
    if not isinstance(command, str):
        raise _invalid(f"the command must be a string, not {_shown(command)}")
    args = launch.get("args")
    args = [] if args is None else args
    if not isinstance(args, list):
        raise _invalid(f"args must be a list of strings, not {_shown(args)}")
    for index, arg in enumerate(args):
        if not isinstance(arg, str):
            raise _invalid(f"args[{index}] must be a string, not {_shown(arg)}")
    env = launch.get("env")
    env = {} if env is None else env
    if not isinstance(env, Mapping):
        raise _invalid(f"env must map names to strings, not {_shown(env)}")
    for name, value in env.items():
        if not isinstance(value, str):
            raise _invalid(f"env {_shown(name)} must be a string, not {_shown(value)}")
    cwd = launch.get("cwd")
    if cwd is not None and not isinstance(cwd, str):
        raise _invalid(f"cwd must be a string, not {_shown(cwd)}")
    return command, tuple(args), dict(env), cwd or None


def static_credential(
    *,
    secret: str,
    header_name: str | None,
    header_scheme: str | None,
    fallback_header: str,
) -> tuple[str, dict[str, Any]]:
    """Validate and encrypt one static secret. No connection is written."""
    _kind, config = build_auth(AuthKind.STATIC.value, header_name or fallback_header, header_scheme)
    try:
        HeaderAuth(header_name=config["header_name"], scheme=config["scheme"]).render(secret)
    except EndpointRejected as exc:
        raise _invalid(str(exc)) from exc
    # Enough to tell which credential is stored, never a usable value.
    config["hint"] = f"{secret[:2]}{secret[-2:]}" if len(secret) > 4 else ""
    try:
        ciphertext = mcp_cipher().encrypt(secret)
    except CredentialCipherError as exc:
        raise _no_encryption_key() from exc
    return ciphertext, config


def render_secret_hint(stored: Any) -> str | None:
    """A stored two-and-two hint as ``ab****yz``, or ``None`` when there is none."""
    if not isinstance(stored, str) or len(stored) < 4:
        return None
    return f"{stored[:2]}{'*' * 4}{stored[-2:]}"


def optional_static_credential(
    *,
    secret: str | None,
    header_name: str | None,
    header_scheme: str | None,
    fallback_header: str,
) -> tuple[str | None, dict[str, Any] | None]:
    """Encrypt a secret when the request carried one."""
    if not secret:
        return None, None
    return static_credential(
        secret=secret,
        header_name=header_name,
        header_scheme=header_scheme,
        fallback_header=fallback_header,
    )


def sealed_launch_spec(
    launch_spec: Mapping[str, Any] | None,
    secrets: Mapping[str, str],
    *,
    location: ExecutionLocation,
    label: str | None = None,
) -> dict[str, Any] | None:
    """Copy a launch spec with its ``secret://`` values encrypted.

    The value lives as ciphertext under the reference's name; ``None`` means the spec
    declares nothing to seal. ``label`` names an imported draft in a refusal.
    """
    spec = dict(launch_spec) if isinstance(launch_spec, Mapping) else {}
    env = {str(key): str(value) for key, value in (spec.get("env") or {}).items()}
    wanted = launch.declared_secret_names(env)
    if not wanted:
        return None
    sealing = {name: secrets[name] for name in wanted if name in secrets}
    if refusal := _key_refusal(location, sealing):
        raise _invalid(f"{label}: {refusal}" if label else refusal)
    try:
        cipher = mcp_cipher()
    except CredentialCipherError as exc:
        raise _no_encryption_key() from exc
    stored = {str(key): str(value) for key, value in (spec.get("env_secrets") or {}).items()}
    for name in wanted:
        if name in secrets:
            stored[name] = cipher.encrypt(secrets[name])
    spec["env_secrets"] = stored
    return spec


def _key_refusal(location: ExecutionLocation, keys: Mapping[str, str]) -> str | None:
    """Why a program's keys cannot be sealed, or ``None``."""
    if refusal := sandbox.short_key_refusal(location, keys):
        return refusal
    for name, value in keys.items():
        if "\0" in value or len(value.encode()) > MAX_SECRET_BYTES:  # as the claim and the host do
            return f"Secret {name} must be at most {MAX_SECRET_BYTES} bytes, without NUL"
    return None


def edited_launch_spec(
    existing: Mapping[str, Any],
    submitted: Mapping[str, Any] | None,
    keys: Mapping[str, str],
    *,
    transport: Transport,
    location: ExecutionLocation,
) -> dict[str, Any] | None:
    """The launch an edit stores: the submitted one, or the stored one, with its keys.

    ``None`` when it equals the stored launch, so an edit that changes nothing does not
    count as a new target.
    """
    launch_spec = None
    if submitted is not None:
        _unused_url, launch_spec = validate_target(
            transport=transport, location=location, url=None, launch=submitted
        )
    try:
        launch_spec, keys = launch.edited_secret_env(existing, launch_spec, keys)
    except LaunchPlanError as exc:
        raise _invalid(str(exc)) from exc
    if keys:
        launch_spec = sealed_launch_spec(launch_spec, keys, location=location) or launch_spec
    if launch_spec == existing.get("launch_spec"):
        return None
    return launch_spec


def without_unusable(
    result: config_import.ImportResult,
    locations: Mapping[str, str],
    existing: Sequence[Mapping[str, Any]],
) -> config_import.ImportResult:
    """The paste, with each server that a save would refuse moved to ``rejected`` with the reason.

    So is one that ``existing``, the owner's connections, already holds. Left to the save are the
    values its owner has still to give.
    """
    drafts: list[config_import.ImportDraft] = []
    rejected = list(result.rejected)
    for draft in result.drafts:
        location = parse_location(locations.get(draft.label, draft.location))
        if refusal := _already_added(draft, existing) or _draft_refusal(draft, location):
            rejected.append((draft.label, refusal))
        else:
            drafts.append(draft)
    return replace(result, drafts=tuple(drafts), rejected=tuple(rejected))


def _already_added(
    draft: config_import.ImportDraft, existing: Sequence[Mapping[str, Any]]
) -> str | None:
    """Why ``draft`` is not added a second time, or ``None``.

    A connection of its name and target keeps the key it has: a paste replaces none.
    """
    if not any(row["label"] == draft.label and _same_target(draft, row) for row in existing):
        return None
    if draft.secrets:
        return (
            "already added, and it keeps the key stored with it; to use another key, "
            "disconnect it first or give this entry another name"
        )
    return "already added; to add it a second time, give this entry another name"


def _same_target(draft: config_import.ImportDraft, row: Mapping[str, Any]) -> bool:
    """Whether ``row`` reaches what ``draft`` does, and a save would not resume its setup."""
    if draft.launch is not None:
        entry = {
            "command": draft.launch.command,
            "args": draft.launch.args,
            "env": draft.launch.env,
        }
        stored = row["launch_spec"]
        return bool(stored) and launch.same_server(entry, stored)
    try:
        url, _launch = _draft_target(draft, ExecutionLocation.REMOTE)
    except Refused:
        return False
    # What create_mcp_connections resumes in place of adding: a sign-in never finished.
    resumed = (
        not draft.secrets
        and row["auth_kind"] in {AuthKind.NONE, AuthKind.OAUTH}
        and row["access_token_ciphertext"] is None
        and row["refresh_token_ciphertext"] is None
        and row["account_label"] is None
        and row["status"] != ConnectionStatus.ACTIVE
    )
    return row["url"] == url and not resumed


def _draft_refusal(draft: config_import.ImportDraft, location: ExecutionLocation) -> str | None:
    """Why a save at ``location`` would refuse ``draft`` as it was pasted, or ``None``."""
    if refusal := sandbox.refusal(location, draft.auth_kind):
        return refusal
    if draft.launch is not None and (key := launch.key_in_an_argument(draft.launch)):
        return (
            f"an argument names {key}, which is stored as a key, and every process of the "
            f"sandbox can read an argument; take ${{{key}}} out of args and use a server or "
            f"an option that reads {key} from its environment"
        )
    try:
        _draft_target(draft, location)
    except Refused as exc:
        return draft.unpinned or exc.message
    pasted = {secret.name: secret.value for secret in draft.secrets if secret.value is not None}
    if draft.transport is Transport.STDIO:
        return _key_refusal(location, pasted)
    try:
        for secret in draft.secrets:
            # One still to be given stands in as "x": what may be wrong already is its header.
            draft.header_auth.render(secret.value or "x")
    except EndpointRejected as exc:
        return str(exc)
    return None


def _draft_target(
    draft: config_import.ImportDraft, location: ExecutionLocation
) -> tuple[str | None, dict[str, Any] | None]:
    """The address or launch a save stores for ``draft``."""
    launch_spec = None
    if draft.launch is not None:
        launch_spec = {
            "command": draft.launch.command,
            "args": list(draft.launch.args),
            "env": dict(draft.launch.env),
            "cwd": draft.launch.cwd,
        }
    return validate_target(
        transport=draft.transport, location=location, url=draft.url, launch=launch_spec
    )


def import_secrets(
    draft: config_import.ImportDraft, *, server_secrets: Mapping[str, Mapping[str, str]]
) -> dict[str, str]:
    """Values an imported draft carries or the caller supplied for it."""
    secrets = {secret.name: secret.value for secret in draft.secrets if secret.value}
    supplied = server_secrets.get(draft.label, {})
    for secret in draft.secrets:
        value = supplied.get(secret.name)
        if secret.value is None and value is not None:
            secrets[secret.name] = value
    return secrets


def _with_settings(
    draft: config_import.ImportDraft,
    launch_spec: Mapping[str, Any] | None,
    secrets: Mapping[str, str],
) -> tuple[dict[str, Any], dict[str, str]]:
    """The launch with each short setting its owner typed in as a plain value, and the keys left."""
    spec = dict(launch_spec or {})
    typed = {secret.name for secret in draft.secrets if secret.value is None and not secret.is_key}
    settings = {
        name: value
        for name, value in secrets.items()
        if name in typed and config_import.is_plain_setting(name, value)
    }
    spec["env"] = {**(spec.get("env") or {}), **settings}
    return spec, {name: value for name, value in secrets.items() if name not in settings}


def prepare_import_draft(
    draft: config_import.ImportDraft,
    *,
    user_id: str,
    locations: Mapping[str, str],
    server_secrets: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    """One import draft, with credentials encrypted and nothing written yet."""
    parsed_location = parse_location(locations.get(draft.label, draft.location))
    url, launch_spec = _draft_target(draft, parsed_location)
    auth_config: dict[str, Any] = {}
    if draft.auth_kind is AuthKind.STATIC and draft.secrets:
        header_name = draft.secrets[0].name
        auth_config = {
            "header_name": header_name,
            "scheme": draft.header_auth.scheme
            if header_name == draft.header_auth.header_name
            else "",
        }
    secrets = import_secrets(draft, server_secrets=server_secrets)
    access_token_ciphertext = None
    auth_config_patch = None
    sealed_spec = None
    if secrets and draft.transport is Transport.STDIO:
        launch_spec, secrets = _with_settings(draft, launch_spec, secrets)
        sealed_spec = sealed_launch_spec(
            launch_spec, secrets, location=parsed_location, label=draft.label
        )
    elif secrets:
        header_name = str(auth_config.get("header_name") or "Authorization")
        secret = secrets.get(header_name)
        if secret is not None:
            try:
                access_token_ciphertext, auth_config_patch = static_credential(
                    secret=secret,
                    header_name=header_name,
                    header_scheme=str(auth_config.get("scheme") or ""),
                    fallback_header=header_name,
                )
            except Refused as exc:
                raise _invalid(f"{draft.label}: {exc.message}") from exc
    return {
        "user_id": user_id,
        "label": draft.label,
        "transport": draft.transport.value,
        "location": parsed_location.value,
        "url": url,
        "launch_spec": launch_spec,
        "auth_kind": draft.auth_kind.value,
        "auth_config": auth_config,
        "template": None,
        "reuse_pending": not draft.secrets,
        "access_token_ciphertext": access_token_ciphertext,
        "auth_config_patch": auth_config_patch,
        "sealed_launch_spec": sealed_spec,
    }


async def store_static_secret(
    store: McpConnectionRepository,
    *,
    row: Mapping[str, Any],
    secret: str,
    header_name: str | None,
    header_scheme: str | None,
    replaces_identity: bool,
    expected_epoch: int | None = None,
) -> bool:
    """Encrypt and store one static credential."""
    ciphertext, config = static_credential(
        secret=secret,
        header_name=header_name,
        header_scheme=header_scheme,
        fallback_header=header_of(row),
    )
    epoch = int(row["authorization_epoch"]) if expected_epoch is None else expected_epoch
    return await store.set_mcp_credential(
        connection_id=int(row["id"]),
        expected_authorization_epoch=epoch,
        access_token_ciphertext=ciphertext,
        auth_config_patch=config,
        bump_epoch=replaces_identity,
    )


def header_of(row: Mapping[str, Any]) -> str:
    """The header name a connection's static credential is injected as."""
    config = row.get("auth_config")
    settings = config if isinstance(config, Mapping) else {}
    return str(settings.get("header_name") or "Authorization")
