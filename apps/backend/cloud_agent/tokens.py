"""Capability tokens this control plane signs (issue #1041).

A worker token is bound to one ``(job_id, attempt_id, lease_generation)`` triple. The runner, a
trusted process outside the sandbox, holds it; it never enters the sandbox. It authorizes its own
attempt only, and it needs no revocation: once the attempt is superseded, the fence in the attempt
tables rejects its writes.

A host credential names an enrolled machine. The residency credentials name one chat's resident
process, which outlives the turn it started for: they are stateless and deterministic, and the
relay that accepts one resolves it, on every call, to the chat's turn currently running under that
residency. Each kind has a prefix of its own, so no parser accepts another's credential.

Everything is signed with ``AGENT_CONTROL_TOKEN_SECRET`` under a domain-separation context.
Rotating the secret invalidates every credential signed with the old one.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from typing import Any

from cloud_agent_shared.shared_protocol import (
    RESIDENCY_GITHUB_CREDENTIAL_PREFIX,
    RESIDENCY_MCP_CREDENTIAL_PREFIX,
    RESIDENCY_MODEL_CREDENTIAL_PREFIX,
)

ENV_SIGNING_SECRET = "AGENT_CONTROL_TOKEN_SECRET"
_SIGNING_CONTEXT = b"agent-job-worker-token:v1"
#: Never the start of a minted token's payload, which is a JSON object. ``deploy/local/dev.sh``
#: derives the same credential for its one host.
_SANDBOX_MANAGER_CONTEXT = b"sandbox-manager-credential:v1:"

_TOKEN_PREFIX = "ajt"
_HOST_TOKEN_PREFIX = "aht"
# The host recognizes these three by their prefix, so both sides spell them from one constant.
_RESIDENCY_MCP_PREFIX = RESIDENCY_MCP_CREDENTIAL_PREFIX.rstrip(".")
_RESIDENCY_GITHUB_PREFIX = RESIDENCY_GITHUB_CREDENTIAL_PREFIX.rstrip(".")
_RESIDENCY_MODEL_PREFIX = RESIDENCY_MODEL_CREDENTIAL_PREFIX.rstrip(".")

#: Text holding one of these, followed by ``.``, is refused where a credential must never be kept,
#: such as an imported memory. A new kind of credential adds its prefix here.
MINTED_CREDENTIAL_PREFIXES: tuple[str, ...] = (
    _TOKEN_PREFIX,
    _HOST_TOKEN_PREFIX,
    _RESIDENCY_MCP_PREFIX,
    _RESIDENCY_GITHUB_PREFIX,
    _RESIDENCY_MODEL_PREFIX,
)

#: The one worker scope; a token naming any other does not parse.
SCOPE_FULL = "full"
SCOPE_HOST = "host"
SCOPE_MCP_RESIDENCY = "mcp_residency"
SCOPE_GITHUB_RESIDENCY = "github_residency"
SCOPE_MODEL_RESIDENCY = "model_residency"


class InvalidAgentToken(Exception):
    """Raised when a worker or residency token is malformed, mis-signed, or truncated."""


class InvalidHostToken(Exception):
    """Raised when a host credential is malformed, mis-signed, or truncated."""


class SigningKeyMissing(ValueError):
    """The signing secret is unset: the deployment's fault, so HTTP callers answer 503, not 401."""


def signing_key_configured() -> bool:
    """Whether this deployment can mint and verify credentials at all."""
    try:
        _signing_key()
    except SigningKeyMissing:
        return False
    return True


def _signing_key() -> bytes:
    """Return the HMAC key, refusing an unset secret: a default would be shared by everyone."""
    from cloud_agent.settings import setting_env

    secret = (setting_env(ENV_SIGNING_SECRET) or "").encode()
    if not secret:
        raise SigningKeyMissing(f"{ENV_SIGNING_SECRET} must be set to sign or verify credentials")
    return hashlib.sha256(_SIGNING_CONTEXT + secret).digest()


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _mint(prefix: str, claims: dict[str, Any]) -> str:
    payload = json.dumps(claims, separators=(",", ":"), sort_keys=True).encode()
    signature = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    return f"{prefix}.{_b64encode(payload)}.{_b64encode(signature)}"


def _verified_claims(
    token: str, prefix: str, scope: str, invalid: type[InvalidAgentToken | InvalidHostToken]
) -> dict[str, Any]:
    """Return a token's claims once its prefix, signature and scope hold, else raise ``invalid``."""
    if not token:
        raise invalid("empty token")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != prefix:
        raise invalid("malformed token")
    try:
        payload = _b64decode(parts[1])
        signature = _b64decode(parts[2])
    except (ValueError, TypeError) as exc:
        raise invalid("undecodable token") from exc
    expected = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        raise invalid("bad signature")
    try:
        claims = json.loads(payload)
        named = str(claims["s"])
    except (KeyError, TypeError, ValueError) as exc:
        raise invalid("bad claims") from exc
    if named != scope:
        worker = scope == SCOPE_FULL
        raise invalid(f"unknown scope {named!r}" if worker else f"not a {scope} credential")
    return claims


def mint_worker_token(*, job_id: str, attempt_id: int, lease_generation: int) -> str:
    """Mint a capability token bound to one attempt's fencing triple."""
    return _mint(
        _TOKEN_PREFIX,
        {"j": job_id, "a": attempt_id, "g": lease_generation, "s": SCOPE_FULL},
    )


def parse_worker_token(token: str) -> dict[str, Any]:
    """Verify a worker token and return its fencing triple.

    Raises :class:`InvalidAgentToken` (401), or :class:`SigningKeyMissing` (503) when no signature
    can be checked.
    """
    claims = _verified_claims(token, _TOKEN_PREFIX, SCOPE_FULL, InvalidAgentToken)
    try:
        return {
            "job_id": str(claims["j"]),
            "attempt_id": int(claims["a"]),
            "lease_generation": int(claims["g"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidAgentToken("bad claims") from exc


def mint_host_token(*, host: str) -> str:
    """Mint the credential a host receives when it enrolls.

    The control plane stores its ``sha256`` only, and clearing that revokes it. The nonce makes
    every enrollment's credential different, so re-issuing cannot hand back a revoked one.
    """
    return _mint(_HOST_TOKEN_PREFIX, {"h": host, "n": secrets.token_hex(8), "s": SCOPE_HOST})


def sandbox_manager_token(*, host: str) -> str:
    """The credential one host's sandbox manager accepts, and no other host's.

    Derived rather than stored: server setup writes it into the host's configuration, and the
    control plane derives it again for every call. A host learns its own only, so an address it
    advertises can receive nothing that opens another machine.
    """
    if not host:
        raise ValueError("a sandbox manager credential needs a host")
    message = _SANDBOX_MANAGER_CONTEXT + host.encode()
    return hmac.new(_signing_key(), message, hashlib.sha256).hexdigest()


def parse_host_token(token: str) -> dict[str, Any]:
    """Verify a host credential and return the machine it names.

    The signature proves only that this service minted it: the caller must still compare its hash
    against the host row, the only thing revocation can act on.
    """
    claims = _verified_claims(token, _HOST_TOKEN_PREFIX, SCOPE_HOST, InvalidHostToken)
    host = str(claims.get("h") or "")
    if not host:
        raise InvalidHostToken("bad claims")
    return {"host": host, "scope": SCOPE_HOST}


def _mint_residency(prefix: str, scope: str, thread_id: str, residency_generation: int) -> str:
    if not thread_id or residency_generation <= 0:
        raise ValueError("a residency credential needs a thread and a residency generation")
    return _mint(prefix, {"t": thread_id, "r": residency_generation, "s": scope})


def _parse_residency(token: str, prefix: str, scope: str) -> dict[str, Any]:
    """Return the residency a credential names; the relay's lookup decides if it authorizes."""
    claims = _verified_claims(token, prefix, scope, InvalidAgentToken)
    try:
        thread_id = str(claims["t"])
        generation = int(claims["r"])
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidAgentToken("bad claims") from exc
    if not thread_id or generation <= 0:
        raise InvalidAgentToken("bad claims")
    return {"thread_id": thread_id, "residency_generation": generation}


def mint_residency_mcp_token(*, thread_id: str, residency_generation: int) -> str:
    """Mint the MCP credential a chat's resident process keeps across turns."""
    return _mint_residency(
        _RESIDENCY_MCP_PREFIX, SCOPE_MCP_RESIDENCY, thread_id, residency_generation
    )


def parse_residency_mcp_token(token: str) -> dict[str, Any]:
    """Verify a residency MCP credential and return the residency it names."""
    return _parse_residency(token, _RESIDENCY_MCP_PREFIX, SCOPE_MCP_RESIDENCY)


def mint_residency_github_token(*, thread_id: str, residency_generation: int) -> str:
    """Mint the placeholder a resident process hands git and ``gh``.

    GitHub refuses it: only the GitHub relay exchanges it, for the owner's own token.
    """
    return _mint_residency(
        _RESIDENCY_GITHUB_PREFIX, SCOPE_GITHUB_RESIDENCY, thread_id, residency_generation
    )


def parse_residency_github_token(token: str) -> dict[str, Any]:
    """Verify a GitHub relay placeholder and return the residency it names."""
    return _parse_residency(token, _RESIDENCY_GITHUB_PREFIX, SCOPE_GITHUB_RESIDENCY)


def mint_residency_model_token(*, thread_id: str, residency_generation: int) -> str:
    """Mint the placeholder a resident process hands its CLI as an API key.

    No provider accepts it: only the model relay exchanges it, for the deployment's own key.
    """
    return _mint_residency(
        _RESIDENCY_MODEL_PREFIX, SCOPE_MODEL_RESIDENCY, thread_id, residency_generation
    )


def parse_residency_model_token(token: str) -> dict[str, Any]:
    """Verify a model relay placeholder and return the residency it names."""
    return _parse_residency(token, _RESIDENCY_MODEL_PREFIX, SCOPE_MODEL_RESIDENCY)
