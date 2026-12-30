"""Encrypted, write-only compute credentials resolved inside the control plane.

Ciphertexts are bound to connection identity and provider, so swapping database
values cannot turn one administrator connection into another.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from cloud_agent.crypto.credential_cipher import CredentialCipher, CredentialCipherError
from cloud_agent.domain.compute import needs_token_reason
from cloud_agent.domain.provider_address import provider_address
from cloud_agent.settings import setting_env

ENV_COMPUTE_SECRET_KEY = "AGENT_COMPUTE_SECRET_KEY"
_DOMAIN = b"cloud-agent/compute-credentials/v1"
#: The providers whose accounts all use one address, a setting that an administrator can change.
ADDRESS_IN_SETTINGS = frozenset({"cloudlab"})


class ComputeSecretError(Exception):
    """A safe error whose message contains no credential or ciphertext."""


class CredentialElsewhere(ComputeSecretError):
    """The credential was entered for another address than the one it is asked for."""

    def __init__(self, entered_for: str | None) -> None:
        super().__init__(needs_token_reason(entered_for)["message"])


class ComputeConnectionReader(Protocol):
    """Only trusted adapters and deployment assembly resolve secrets."""

    async def get_connection(self, connection_id: str) -> dict[str, Any] | None:
        """Read a connection including its encrypted secret."""
        ...

    async def get_deployment_profile(self, profile_id: str) -> dict[str, Any] | None:
        """Read a profile including its bundle and encrypted inputs."""
        ...


class ComputeSecretStore:
    """Encrypt secrets for storage and resolve stable references on demand."""

    def __init__(self, connections: ComputeConnectionReader, *, key: str | None = None) -> None:
        self._connections = connections
        self._key_override = key
        self._material = ""
        self._cipher: CredentialCipher | None = None
        self._refresh_cipher()

    def _refresh_cipher(self) -> None:
        material = (
            self._key_override
            if self._key_override is not None
            else setting_env(ENV_COMPUTE_SECRET_KEY, "") or ""
        )
        if material == self._material:
            return
        self._cipher = None
        if material:
            if len(material.encode()) < 32:
                raise ComputeSecretError("compute encryption key must contain at least 32 bytes")
            self._cipher = CredentialCipher(material, domain=_DOMAIN)
        self._material = material

    @property
    def repository(self) -> ComputeConnectionReader:
        """Expose the trusted reader to the deployment resolver only."""
        return self._connections

    @property
    def configured(self) -> bool:
        """Whether credential writes and resolution can be safely performed."""
        self._refresh_cipher()
        return self._cipher is not None

    def encrypt(self, connection_id: str, provider_id: str, secret: str) -> str:
        """Bind a secret to its owner before authenticated encryption."""
        cipher = self._require_cipher()
        payload = json.dumps({"id": connection_id, "provider": provider_id, "secret": secret})
        return cipher.encrypt(payload)

    def decrypt(self, connection_id: str, provider_id: str, ciphertext: str) -> str:
        """Verify identity binding as well as integrity before returning plaintext."""
        cipher = self._require_cipher()
        try:
            payload = json.loads(cipher.decrypt(ciphertext))
            if (
                not isinstance(payload, dict)
                or payload.get("id") != connection_id
                or payload.get("provider") != provider_id
                or not isinstance(payload.get("secret"), str)
            ):
                raise ValueError("invalid binding")
            return str(payload["secret"])
        except (CredentialCipherError, ValueError, TypeError):
            raise ComputeSecretError("compute credential cannot be decrypted") from None

    #: Non-secret connection settings an adapter may read by reference: the
    #: verified host-key list, and where an OpenStack application credential
    #: authenticates and which credential its secret belongs to.
    CONFIGURATION_FIELDS = frozenset({"known_hosts", "auth_url", "application_credential_id"})

    async def resolve(self, reference: str, *, address: str | None = None) -> str:
        """Resolve a private key, API token, or one of a connection's verified settings.

        A token whose provider has its address in the settings is given only for the ``address`` it
        was entered for.
        """
        connection_id, separator, field = reference.partition(":")
        if separator and field not in self.CONFIGURATION_FIELDS:
            raise ComputeSecretError("unsupported compute credential reference")
        record = await self._connections.get_connection(connection_id)
        if record is None:
            raise ComputeSecretError("compute connection no longer exists")
        if field:
            configuration = record.get("configuration") or {}
            value = configuration.get(field)
            if not isinstance(value, str) or not value.strip():
                if field == "known_hosts":
                    raise ComputeSecretError("verified SSH host keys have not been configured")
                raise ComputeSecretError("compute connection setting has not been configured")
            return value
        if record["provider_id"] in ADDRESS_IN_SETTINGS:
            entered_for = record.get("entered_for")
            if not entered_for or provider_address(entered_for) != provider_address(address):
                raise CredentialElsewhere(entered_for)
        return self.decrypt(connection_id, record["provider_id"], record["secret_ciphertext"])

    def _require_cipher(self) -> CredentialCipher:
        self._refresh_cipher()
        if self._cipher is None:
            raise ComputeSecretError("compute secret storage is not configured")
        return self._cipher


class ComputeSecretResolver:
    """Resolve registered connections and database-backed deployment profile inputs."""

    _PROFILE_PREFIX = "stored-profile:"

    def __init__(self, connections: ComputeSecretStore) -> None:
        self._connections = connections

    async def bundle(self, ref: str) -> bytes:
        """Return the immutable source bundle for a stored profile reference."""
        parts = ref.split(":")
        if len(parts) != 3 or parts[0] != "stored-profile" or parts[2] != "bundle":
            raise ComputeSecretError("deployment bundle reference is invalid")
        value = (await self._profile(parts[1])).get("source_bundle")
        if not isinstance(value, (bytes, bytearray, memoryview)):
            raise ComputeSecretError("deployment bundle is unavailable")
        return bytes(value)

    async def resolve(self, ref: str, *, address: str | None = None) -> str:
        """Resolve a stored profile's input, or a registered connection's credential."""
        if not ref.startswith(self._PROFILE_PREFIX):
            return await self._connections.resolve(ref, address=address)
        parts = ref.split(":", 3)
        if len(parts) < 3:
            raise ComputeSecretError("deployment credential reference is not configured")
        profile_id, kind = parts[1], parts[2]
        row = await self._profile(profile_id)
        plaintext = self._connections.decrypt(
            "profile:" + profile_id, "deployment_profile", row["secret_ciphertext"]
        )
        try:
            payload = json.loads(plaintext)
            value = None
            if kind == "environment":
                value = payload.get("environment")
            elif kind == "file" and len(parts) == 4:
                value = payload.get("files", {}).get(parts[3])
        except (ValueError, AttributeError):
            value = None
        if not isinstance(value, str):
            raise ComputeSecretError("deployment credential cannot be decrypted")
        return value

    async def _profile(self, profile_id: str) -> dict[str, Any]:
        row = await self._connections.repository.get_deployment_profile(profile_id)
        if row is None:
            raise ComputeSecretError("deployment profile no longer exists")
        return row
