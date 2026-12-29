"""Encrypt the optional sandbox-archive access key at rest.

The database stores only ciphertext, and a missing key fails closed. A stored policy is

read through :func:`stored_archive_policy` alone, which opens the key before it parses.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from cloud_agent.crypto.credential_cipher import CredentialCipher, CredentialCipherError
from cloud_agent.crypto.domain_cipher import settings_root_key
from cloud_agent_shared.sandbox_archive_settings import (
    SandboxArchivePolicy,
    SandboxArchivePolicyError,
)

_DOMAIN = b"cloud-agent/sandbox-archive-aws/v1"
_SECRET = "aws_secret_access_key"


def _cipher() -> CredentialCipher:
    secret = settings_root_key()
    if len(secret.encode()) < 32:
        raise SandboxArchivePolicyError(
            "A settings encryption key of at least 32 bytes is required to store an AWS secret access key"
        )
    try:
        return CredentialCipher(secret, domain=_DOMAIN)
    except CredentialCipherError as exc:
        raise SandboxArchivePolicyError(str(exc)) from exc


def _open_archive_secret(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Decrypt a stored secret, rejecting plaintext at rest."""
    values = dict(raw)
    secret = values.get(_SECRET)
    if secret in (None, ""):
        values.pop(_SECRET, None)
        return values
    if (
        isinstance(secret, dict)
        and set(secret) == {"ciphertext"}
        and isinstance(secret.get("ciphertext"), str)
    ):
        try:
            values[_SECRET] = _cipher().decrypt(secret["ciphertext"])
        except CredentialCipherError as exc:
            raise SandboxArchivePolicyError(
                "stored AWS secret access key could not be decrypted"
            ) from exc
        return values
    raise SandboxArchivePolicyError("stored AWS secret access key is not encrypted")


def open_archive_secret(raw: Mapping[str, Any]) -> str:
    """The secret access key among stored values, opened; empty without one."""
    return _open_archive_secret(raw).get(_SECRET, "")


def seal_archive_storage(values: Mapping[str, Any]) -> dict[str, Any]:
    """Return a JSON-ready copy whose secret, if any, is ciphertext."""
    sealed = dict(values)
    secret = sealed.get(_SECRET) or ""
    if not secret:
        sealed.pop(_SECRET, None)
        return sealed
    if not isinstance(secret, str):
        raise SandboxArchivePolicyError("AWS secret access key must be a string")
    sealed[_SECRET] = {"ciphertext": _cipher().encrypt(secret)}
    return sealed


def stored_archive_policy(row: Mapping[str, Any] | None) -> SandboxArchivePolicy:
    """The archive policy an ``agent_runner_policy`` row stores, its access key opened.

    Raises:
        SandboxArchivePolicyError: The policy does not parse, or its key does not open.
    """
    if row is None:
        return SandboxArchivePolicy()
    stored = row["sandbox_archive_settings"]
    if isinstance(stored, (str, bytes)):
        # asyncpg returns a JSONB column as its text.
        stored = json.loads(stored)
    if not isinstance(stored, Mapping):
        raise SandboxArchivePolicyError("stored sandbox archive settings are not an object")
    return SandboxArchivePolicy.from_mapping(
        {**_open_archive_secret(stored), "revision": row["sandbox_archive_revision"]}
    )


def archive_settings_payload(
    policy: SandboxArchivePolicy,
    updated_at: Any,
    **extra: Any,
) -> dict[str, Any]:
    """The control plane's read model: the policy, its key, and the admin configured flag.

    The key is for the admin save that keeps a stored secret; no answer carries it.
    """
    payload = policy.as_dict()
    if policy.aws_access_key_id:
        payload["aws_access_key_id"] = policy.aws_access_key_id
    if policy.aws_secret_access_key:
        payload["aws_secret_access_key"] = policy.aws_secret_access_key
    # The wire form omits the default; readers want the resolved value.
    payload["checkpoints_enabled"] = policy.checkpoints_enabled
    payload["aws_secret_access_key_configured"] = bool(policy.aws_secret_access_key)
    payload["updated_at"] = updated_at
    payload.update(extra)
    return payload
