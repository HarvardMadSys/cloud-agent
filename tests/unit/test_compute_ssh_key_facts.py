"""An SSH key in Accounts & SSH keys says what it is, without anything secret.

Saved keys were told apart only by the names administrators gave them, and the
host keys saved on one sat unread in its Edit form. Each key now carries the
fingerprint of its public half and the hosts, type and fingerprint of every
verified host key saved on it, as ``ssh-keygen -l`` prints them.
"""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from cloud_agent.domain.compute import public_connection, ssh_key_facts


def _public_key() -> tuple[str, str]:
    """A fresh OpenSSH public key, and the fingerprint ``ssh-keygen -l`` prints for it."""
    key = (
        ed25519.Ed25519PrivateKey.generate()
        .public_key()
        .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        .decode()
    )
    digest = hashlib.sha256(base64.b64decode(key.split()[1])).digest()
    return key, "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def _record(configuration: dict[str, object], provider_id: str = "existing_ssh") -> dict:
    return {
        "id": "key-1",
        "name": "nodes",
        "provider_id": provider_id,
        "configuration": configuration,
        "status": "verified",
        "masked_summary": "SSH private key configured",
        "revision": 3,
        "secret_ciphertext": "never shown",
    }


def test_a_key_shows_its_public_fingerprint_and_each_verified_host_key() -> None:
    public, public_fingerprint = _public_key()
    host, host_fingerprint = _public_key()
    other, other_fingerprint = _public_key()
    known = "\n".join(
        (
            "# a comment is left out",
            f"203.0.113.7 {host}",
            f"[203.0.113.7]:2222,gpu.example.org {other} with a comment",
            f"@cert-authority *.example.org {host}",
            "",
            "203.0.113.9 ssh-ed25519 not-base64",
            "203.0.113.10 ssh-rsa " + host.split()[1],
            # A pasted key with a stray character, which OpenSSH skips. Saving
            # now refuses one, but a key saved before it did may hold one.
            f"203.0.113.11 ssh-ed25519 {host.split()[1][:12]}.{host.split()[1][12:]}",
            "203.0.113.12 ssh-ed25519",
        )
    )

    shown = public_connection(_record({"public_key": f"{public} nodes", "known_hosts": known}))

    assert shown["public_key_fingerprint"] == public_fingerprint
    assert shown["host_keys"] == [
        {
            "hosts": ["203.0.113.7"],
            "type": "ssh-ed25519",
            "fingerprint": host_fingerprint,
            "marker": None,
        },
        {
            "hosts": ["[203.0.113.7]:2222", "gpu.example.org"],
            "type": "ssh-ed25519",
            "fingerprint": other_fingerprint,
            "marker": None,
        },
        {
            "hosts": ["*.example.org"],
            "type": "ssh-ed25519",
            "fingerprint": host_fingerprint,
            "marker": "@cert-authority",
        },
    ]
    # Not shown, but counted, so the key does not read as holding none.
    assert shown["unreadable_host_keys"] == 4
    assert "secret_ciphertext" not in shown


def test_a_key_saved_before_its_public_half_was_kept_has_no_fingerprint_yet() -> None:
    host, host_fingerprint = _public_key()

    facts = ssh_key_facts({"known_hosts": f"203.0.113.7 {host}\n"})

    assert facts["public_key_fingerprint"] is None
    assert [key["fingerprint"] for key in facts["host_keys"]] == [host_fingerprint]
    assert ssh_key_facts({"known_hosts": "", "public_key": "ssh-ed25519"}) == {
        "public_key_fingerprint": None,
        "host_keys": [],
        "unreadable_host_keys": 0,
    }


def test_only_an_ssh_key_carries_key_facts() -> None:
    public, _ = _public_key()
    facts = {"public_key_fingerprint", "host_keys", "unreadable_host_keys"}

    # Not even a cloud account whose configuration holds a public key.
    account = public_connection(
        _record(
            {"auth_url": "https://chi.tacc.chameleoncloud.org:5000/v3", "public_key": public},
            "chameleon",
        )
    )
    # An SSH key has them with nothing saved beside it yet.
    key = public_connection(_record({}))

    assert not facts & account.keys()
    assert {name: key[name] for name in facts} == {
        "public_key_fingerprint": None,
        "host_keys": [],
        "unreadable_host_keys": 0,
    }


def test_a_connection_says_when_it_was_added() -> None:
    """Shown beside the key's name, with who added it, wherever a key is named."""
    added = datetime(2026, 12, 3, 16, 12, tzinfo=UTC)

    shown = public_connection({**_record({}), "created_at": added})

    assert shown["created_at"] == added
