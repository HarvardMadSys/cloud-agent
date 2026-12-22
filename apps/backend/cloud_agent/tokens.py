"""Capability tokens this control plane signs (issue #1041).

A worker token is bound to one ``(job_id, attempt_id, lease_generation)``
triple. The runner, a trusted process outside the sandbox, holds it to report
its attempt's events, renew the lease and settle the turn; it never enters the
sandbox. It is:

- **narrow in scope** — it authorizes the worker endpoints for its own attempt
  and nothing else;
- **self-revoking** — the token carries the fencing triple, so the moment the
  reaper supersedes that attempt every store write it can attempt is rejected.
  Revocation needs no token blacklist: the fence in the attempt tables is the
  authority.

A host credential names an enrolled machine, and the residency credentials
name one chat's resident process: its MCP credential and its GitHub and model
relay placeholders. Each kind has a prefix of its own, so no parser accepts
another's credential.

Everything here is signed with this service's own secret,
``AGENT_CONTROL_TOKEN_SECRET``, under a domain-separation context that makes a
signature meaningless as anything else. Rotating the secret invalidates every
credential signed with the old one.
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

# Domain separation: a signature over this prefix is meaningless anywhere else.
_TOKEN_PREFIX = "ajt"
_SIGNING_CONTEXT = b"agent-job-worker-token:v1"

# Host credentials get their own prefix — see ``mint_host_token``.
_HOST_TOKEN_PREFIX = "aht"

# A resident process's MCP credential — see ``mint_residency_mcp_token``. The
# host recognizes it by this prefix, so the two are spelled from one constant.
_RESIDENCY_MCP_PREFIX = RESIDENCY_MCP_CREDENTIAL_PREFIX.rstrip(".")

# A resident process's GitHub relay credential — see
# ``mint_residency_github_token``. A prefix of its own, so neither residency
# parser accepts the other's credential.
_RESIDENCY_GITHUB_PREFIX = RESIDENCY_GITHUB_CREDENTIAL_PREFIX.rstrip(".")
# A resident process's model relay placeholder — see
# ``mint_residency_model_token``. A third prefix, for the same reason.
_RESIDENCY_MODEL_PREFIX = RESIDENCY_MODEL_CREDENTIAL_PREFIX.rstrip(".")

#: The prefix of every credential minted here, each followed by ``.``: text
#: holding one is refused where a credential must never be kept, such as a
#: memory imported from a sandbox's notes. A new kind of credential adds its
#: prefix here.
MINTED_CREDENTIAL_PREFIXES: tuple[str, ...] = (
    _TOKEN_PREFIX,
    _HOST_TOKEN_PREFIX,
    _RESIDENCY_MCP_PREFIX,
    _RESIDENCY_GITHUB_PREFIX,
    _RESIDENCY_MODEL_PREFIX,
)


def looks_like_host_token(value: str) -> bool:
    """Whether ``value`` carries the host credential prefix.

    Structural only, and cheap: it decides whether a credential reaches the
    host parser at all, before the signing key is touched. It proves nothing;
    :func:`parse_host_token` and the live row's hash do.
    """
    return value.startswith(f"{_HOST_TOKEN_PREFIX}.")


class InvalidAgentToken(Exception):
    """Raised when a worker token is malformed, mis-signed, or truncated."""


ENV_SIGNING_SECRET = "AGENT_CONTROL_TOKEN_SECRET"


class SigningKeyMissing(ValueError):
    """The signing secret is unset, so no credential can be minted or verified.

    The deployment's fault, not the credential's: one presented now may be
    good, so a parser raises this rather than :class:`InvalidAgentToken`, and
    a caller that answers over HTTP refuses for now (503).
    """


def signing_key_configured() -> bool:
    """Whether this deployment can mint and verify credentials at all."""
    try:
        _signing_key()
    except SigningKeyMissing:
        return False
    return True


def _signing_key() -> bytes:
    """Return the HMAC key derived from this service's own secret.

    Raises:
        SigningKeyMissing: If the secret is unset. Refusing to mint is the only safe
            answer — a default would make every deployment share a signing
            root, which is worse than the coupling this replaced.
    """
    from cloud_agent.settings import setting_env

    secret = (setting_env(ENV_SIGNING_SECRET) or "").encode()
    if not secret:
        raise SigningKeyMissing(f"{ENV_SIGNING_SECRET} must be set to sign or verify credentials")
    return hashlib.sha256(_SIGNING_CONTEXT + secret).digest()


def _b64encode(raw: bytes) -> str:
    """URL-safe base64 without padding."""
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(value: str) -> bytes:
    """Decode URL-safe base64 that had its padding stripped."""
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


# One worker scope. ``full`` is held by the runner (a trusted process outside
# the sandbox): it reports events, renews the lease and drives terminal
# transitions. A sandbox carries no worker token at all: it reaches tools with
# its residency's MCP credential (``mint_residency_mcp_token``) and never with
# this one. A token naming any other scope does not parse.
SCOPE_FULL = "full"
_VALID_SCOPES = (SCOPE_FULL,)

# ``host`` is a scope too, and it is deliberately *not* in the tuple above.
#
# A worker token names an attempt; a host token names a machine, and lives for
# as long as that machine is enrolled. Putting them in one namespace would mean
# ``mint_worker_token(scope="host")`` could produce a machine credential bound
# to an attempt, and ``parse_worker_token`` would have to be trusted to notice.
# Separate prefixes make the two mutually unparseable, so the check is
# structural rather than a comparison somebody has to remember to write.
SCOPE_HOST = "host"

# ``mcp_residency`` is the MCP credential of a chat's resident process, which
# outlives the turn it started for. A per-attempt token cannot serve
# it: the next turn is a different job, so the process would have to restart
# for every message just to receive a fresh token. This one names the
# residency instead — the thread and the residency generation — and the relay
# resolves it, on every call, to the attempt of that thread currently running
# under that residency. Like a host token it has its own prefix, so neither
# parser can be handed the other's credential.
SCOPE_MCP_RESIDENCY = "mcp_residency"

# ``github_residency`` is the placeholder a resident process hands git and
# ``gh`` for GitHub. It buys nothing at GitHub itself: only the GitHub relay
# accepts it, and exchanges it for the owner's own GitHub token while the
# residency is serving a running turn, exactly as the MCP relay resolves an
# ``mcp_residency`` credential. A separate scope and prefix, so a tool
# credential cannot push and a GitHub credential cannot call tools.
SCOPE_GITHUB_RESIDENCY = "github_residency"
# ``model_residency`` is the placeholder a resident process hands its CLI as an
# API key on a connection the deployment provides. No provider accepts it: the
# model relay exchanges it for the deployment's key while that residency is
# serving a running turn on that connection. A separate scope and prefix, so
# neither an MCP nor a GitHub credential is ever read as it, or it as them.
SCOPE_MODEL_RESIDENCY = "model_residency"


def mint_worker_token(
    *,
    job_id: str,
    attempt_id: int,
    lease_generation: int,
    scope: str = SCOPE_FULL,
) -> str:
    """Mint a capability token bound to one attempt's fencing triple."""
    if scope not in _VALID_SCOPES:
        raise ValueError(f"scope must be one of {_VALID_SCOPES}, got {scope!r}")
    payload = json.dumps(
        {"j": job_id, "a": attempt_id, "g": lease_generation, "s": scope},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    signature = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    return f"{_TOKEN_PREFIX}.{_b64encode(payload)}.{_b64encode(signature)}"


def parse_worker_token(token: str) -> dict[str, Any]:
    """Verify a worker token and return its fencing triple.

    Returns ``{"job_id", "attempt_id", "lease_generation", "scope"}``. Raises
    :class:`InvalidAgentToken` on any structural or signature problem — the
    caller maps that to 401 — and :class:`SigningKeyMissing`, a 503, when no
    signature can be checked.
    """
    if not token:
        raise InvalidAgentToken("empty token")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != _TOKEN_PREFIX:
        raise InvalidAgentToken("malformed token")
    try:
        payload = _b64decode(parts[1])
        signature = _b64decode(parts[2])
    except (ValueError, TypeError) as exc:
        raise InvalidAgentToken("undecodable token") from exc

    expected = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        raise InvalidAgentToken("bad signature")

    try:
        claims = json.loads(payload)
        scope = str(claims["s"])
        if scope not in _VALID_SCOPES:
            raise InvalidAgentToken(f"unknown scope {scope!r}")
        return {
            "job_id": str(claims["j"]),
            "attempt_id": int(claims["a"]),
            "lease_generation": int(claims["g"]),
            "scope": scope,
        }
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise InvalidAgentToken("bad claims") from exc


class InvalidHostToken(Exception):
    """Raised when a host credential is malformed, mis-signed, or truncated."""


def mint_host_token(*, host: str) -> str:
    """Mint the credential a host receives when it enrolls.

    Unlike a worker token this is not self-revoking — there is no attempt whose
    fence expires under it — so revocation is external: the control plane
    stores only ``sha256`` of this string, and clearing that column kills the
    credential. That is why a nonce is included. Two enrollments of the same
    host must produce two different credentials, otherwise revoking one and
    re-issuing would hand back the token that was just revoked.
    """
    payload = json.dumps(
        {"h": host, "n": secrets.token_hex(8), "s": SCOPE_HOST},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    signature = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    return f"{_HOST_TOKEN_PREFIX}.{_b64encode(payload)}.{_b64encode(signature)}"


def parse_host_token(token: str) -> dict[str, Any]:
    """Verify a host credential and return the machine it names.

    Returns ``{"host", "scope"}``. The signature proves this service minted it;
    it does **not** prove the credential is still valid. The caller must still
    compare its hash against the host row, because that comparison is the only
    thing revocation can act on.
    """
    if not token:
        raise InvalidHostToken("empty token")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != _HOST_TOKEN_PREFIX:
        raise InvalidHostToken("malformed token")
    try:
        payload = _b64decode(parts[1])
        signature = _b64decode(parts[2])
    except (ValueError, TypeError) as exc:
        raise InvalidHostToken("undecodable token") from exc

    expected = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        raise InvalidHostToken("bad signature")

    try:
        claims = json.loads(payload)
        if str(claims.get("s")) != SCOPE_HOST:
            raise InvalidHostToken("not a host credential")
        host = str(claims["h"])
        if not host:
            raise InvalidHostToken("bad claims")
        return {"host": host, "scope": SCOPE_HOST}
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise InvalidHostToken("bad claims") from exc


def mint_residency_mcp_token(*, thread_id: str, residency_generation: int) -> str:
    """Mint the MCP credential a chat's resident process keeps across turns.

    Stateless and deterministic: every mint for one residency yields the same
    credential, so nothing has to be stored to recognize it again. It needs no
    renewal or revocation of its own. It authorizes only while that residency
    generation is the chat's current, unexpired one *and* one of the chat's
    turns is running under it; a rotated or released residency, a deleted
    chat, a stopped turn or an idle process leaves it buying nothing.
    """
    return _mint_residency(
        _RESIDENCY_MCP_PREFIX,
        SCOPE_MCP_RESIDENCY,
        thread_id=thread_id,
        residency_generation=residency_generation,
    )


def parse_residency_mcp_token(token: str) -> dict[str, Any]:
    """Verify a residency MCP credential and return the residency it names.

    Returns ``{"thread_id", "residency_generation"}``. Like a host token's
    signature, this proves only that this service minted it; whether it still
    authorizes anything is the relay's lookup.
    """
    return _parse_residency(token, _RESIDENCY_MCP_PREFIX, SCOPE_MCP_RESIDENCY)


def _mint_residency(prefix: str, scope: str, *, thread_id: str, residency_generation: int) -> str:
    """Sign a residency credential of one scope; see the public minters."""
    if not thread_id or residency_generation <= 0:
        raise ValueError("a residency credential needs a thread and a residency generation")
    payload = json.dumps(
        {"t": thread_id, "r": residency_generation, "s": scope},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    signature = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    return f"{prefix}.{_b64encode(payload)}.{_b64encode(signature)}"


def _parse_residency(token: str, prefix: str, scope: str) -> dict[str, Any]:
    """Verify a residency credential of one scope and return what it names."""
    if not token:
        raise InvalidAgentToken("empty token")
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != prefix:
        raise InvalidAgentToken("malformed token")
    try:
        payload = _b64decode(parts[1])
        signature = _b64decode(parts[2])
    except (ValueError, TypeError) as exc:
        raise InvalidAgentToken("undecodable token") from exc

    expected = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        raise InvalidAgentToken("bad signature")

    try:
        claims = json.loads(payload)
        if str(claims.get("s")) != scope:
            raise InvalidAgentToken(f"not a {scope} credential")
        thread_id = str(claims["t"])
        generation = int(claims["r"])
        if not thread_id or generation <= 0:
            raise InvalidAgentToken("bad claims")
        return {"thread_id": thread_id, "residency_generation": generation}
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise InvalidAgentToken("bad claims") from exc


def mint_residency_github_token(*, thread_id: str, residency_generation: int) -> str:
    """Mint the GitHub relay placeholder a chat's resident process keeps.

    Like :func:`mint_residency_mcp_token` it is stateless and deterministic,
    so the process keeps it across turns and nothing is stored to recognize
    it. It is not a GitHub credential: GitHub refuses it. The GitHub relay
    accepts it only while that residency is the chat's current one and one of
    the chat's turns is running under it, and only then exchanges it for the
    owner's own GitHub token.
    """
    return _mint_residency(
        _RESIDENCY_GITHUB_PREFIX,
        SCOPE_GITHUB_RESIDENCY,
        thread_id=thread_id,
        residency_generation=residency_generation,
    )


def parse_residency_github_token(token: str) -> dict[str, Any]:
    """Verify a GitHub relay placeholder and return the residency it names.

    Returns ``{"thread_id", "residency_generation"}``. The signature proves only
    that this service minted it; the relay's lookup decides whether it still
    authorizes anything.
    """
    return _parse_residency(token, _RESIDENCY_GITHUB_PREFIX, SCOPE_GITHUB_RESIDENCY)


def mint_residency_model_token(*, thread_id: str, residency_generation: int) -> str:
    """Mint the model relay placeholder a chat's resident process keeps.

    Stateless and deterministic like the other residency credentials. It is
    not a provider key: every provider refuses it. The model relay accepts it
    only while that residency is the chat's current one and is serving a
    running turn on a connection the deployment provides, and only then sends
    the request on with the deployment's own key.
    """
    return _mint_residency(
        _RESIDENCY_MODEL_PREFIX,
        SCOPE_MODEL_RESIDENCY,
        thread_id=thread_id,
        residency_generation=residency_generation,
    )


def parse_residency_model_token(token: str) -> dict[str, Any]:
    """Verify a model relay placeholder and return the residency it names.

    Returns ``{"thread_id", "residency_generation"}``. The signature proves only
    that this service minted it; the relay's lookup decides whether it still
    authorizes anything.
    """
    return _parse_residency(token, _RESIDENCY_MODEL_PREFIX, SCOPE_MODEL_RESIDENCY)
