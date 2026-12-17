"""Saving takes exactly the verified host-key lines OpenSSH reads.

Saving read each known_hosts line with cryptography, which decodes base64
leniently, splits fields at any whitespace and loads key types OpenSSH 10 no
longer reads, and it let any marker through. So a pasted key with a stray
character, a non-breaking space copied from a web page, an unknown marker, a
DSA key or an RSA key under 1024 bits was saved, yet OpenSSH, which setup and
every server connection run, skipped the line: it verified no machine. Each
verdict below is OpenSSH 10.0p2's, the client in the control-plane image, as
``ssh-keygen -l -F`` reported it for the line's host and a line of the same kind.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from cloud_agent.domain.compute import ComputeRefusal, ssh_key_facts
from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent.providers.compute.compute_registry import build_registry

PRIVATE_KEY = (
    ed25519.Ed25519PrivateKey.generate()
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    )
    .decode()
)
HOST = "203.0.113.7"
BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _string(value: bytes) -> bytes:
    return struct.pack(">I", len(value)) + value


def _mpint(value: int) -> bytes:
    return _string(value.to_bytes(value.bit_length() // 8 + 1, "big"))


def _key(key_type: str, *fields: bytes) -> str:
    """An OpenSSH public key built field by field, as its blob holds them."""
    blob = _string(key_type.encode()) + b"".join(fields)
    return f"{key_type} {base64.b64encode(blob).decode()}"


def _rsa(bits: int) -> str:
    return _key("ssh-rsa", _mpint(65537), _mpint((1 << (bits - 1)) | 1))


def _padding_bit_set(text: str) -> str:
    """Base64 text with a bit set among the unused ones before its ``=``."""
    last = text.index("=") - 1
    return text[:last] + BASE64[BASE64.index(text[last]) ^ 1] + text[last + 1 :]


def _openssh(public_key) -> str:
    return public_key.public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    ).decode()


ED25519 = _openssh(ed25519.Ed25519PrivateKey.generate().public_key())
ED_TYPE, ED_BLOB = ED25519.split()
ECDSA = _openssh(ec.generate_private_key(ec.SECP256R1()).public_key())
EC_TYPE, EC_BLOB = ECDSA.split()
RSA_BLOB = _rsa(2048).split()[1]
RAW_ED25519 = (
    ed25519.Ed25519PrivateKey.generate()
    .public_key()
    .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
)
EC_POINT = (
    ec.generate_private_key(ec.SECP256R1())
    .public_key()
    .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
)
# HOST as ``ssh-keygen -H`` hashes it: |1|salt|hash.
SALT = bytes(range(20))
SALT_TEXT = base64.b64encode(SALT).decode()
HASH_TEXT = base64.b64encode(hmac.new(SALT, HOST.encode(), hashlib.sha1).digest()).decode()

CASES = [
    ("an Ed25519 key", f"{HOST} {ED25519}", True),
    ("an ECDSA key for two hosts, with a comment", f"web,[web]:2222 {ECDSA} web-1", True),
    ("an RSA key of 3072 bits", f"{HOST} {_rsa(3072)}", True),
    ("an RSA key of 1024 bits", f"{HOST} {_rsa(1024)}", True),
    ("an RSA key of 16384 bits", f"{HOST} {_rsa(16384)}", True),
    ("an RSA key typed rsa-sha2-256", f"{HOST} rsa-sha2-256 {RSA_BLOB}", True),
    ("an RSA key typed rsa-sha2-512", f"{HOST} rsa-sha2-512 {RSA_BLOB}", True),
    ("a hashed host name", f"|1|{SALT_TEXT}|{HASH_TEXT} {ED25519}", True),
    ("a certificate authority", f"@cert-authority *.example.org {ED25519}", True),
    ("a revoked key", f"@revoked {HOST} {ED25519}", True),
    (
        "a security key",
        f"{HOST} " + _key("sk-ssh-ed25519@openssh.com", _string(RAW_ED25519), _string(b"ssh:")),
        True,
    ),
    (
        "an ECDSA security key",
        f"{HOST} "
        + _key(
            "sk-ecdsa-sha2-nistp256@openssh.com",
            _string(b"nistp256"),
            _string(EC_POINT),
            _string(b"ssh:"),
        ),
        True,
    ),
    ("tabs between the fields", f"{HOST}\t{ED_TYPE}\t{ED_BLOB}", True),
    ("spaces and a tab before the host", f"  \t{HOST} {ED25519}", True),
    ("a Windows line ending", f"{HOST} {ED25519}\r", True),
    # OpenSSH's base64 skips ASCII whitespace other than the field separators.
    ("a vertical tab inside the key", f"{HOST} {ED_TYPE} {ED_BLOB[:10]}\v{ED_BLOB[10:]}", True),
    ("a stray character in the key", f"{HOST} {ED_TYPE} {ED_BLOB[:12]}.{ED_BLOB[12:]}", False),
    # As copied from a web page or a chat message.
    ("a non-breaking space before the key", f"{HOST} {ED_TYPE}\u00a0{ED_BLOB}", False),
    ("a non-breaking space after the host", f"{HOST}\u00a0{ED25519}", False),
    ("a form feed between two lines", f"198.51.100.1 {ED25519}\f{HOST} {ED25519}", False),
    ("a line separator between two lines", f"198.51.100.1 {ED25519}\u2028{HOST} {ED25519}", False),
    ("an unknown marker", f"@trusted {HOST} {ED25519}", False),
    ("a marker in capitals", f"@REVOKED {HOST} {ED25519}", False),
    ("two markers", f"@revoked @cert-authority *.example.org {ED25519}", False),
    (
        "a DSA key",
        f"{HOST} " + _key("ssh-dss", *(_mpint(value) for value in (23, 11, 4, 9))),
        False,
    ),
    ("an RSA key of 768 bits", f"{HOST} {_rsa(768)}", False),
    ("an RSA key of 16385 bits", f"{HOST} {_rsa(16385)}", False),
    ("a blob that names another type", f"{HOST} ssh-rsa {ED_BLOB}", False),
    (
        "data after the key",
        f"{HOST} {ED_TYPE} " + base64.b64encode(base64.b64decode(ED_BLOB) + _string(b"X")).decode(),
        False,
    ),
    ("base64 without its padding", f"{HOST} {EC_TYPE} {EC_BLOB.rstrip('=')}", False),
    ("a padding bit set in the key", f"{HOST} {EC_TYPE} {_padding_bit_set(EC_BLOB)}", False),
    ("extra padding after the key", f"{HOST} {ED_TYPE} {ED_BLOB}==", False),
    ("a comment glued to the key", f"{HOST} {ED25519}#web-1", False),
    ("a cut-off key", f"{HOST} {ED_TYPE} {ED_BLOB[:-4]}", False),
    ("no key", f"{HOST} ssh-ed25519", False),
    (
        "a hashed host with a stray character in its salt",
        f"|1|{SALT_TEXT[:5]}.{SALT_TEXT[5:]}|{HASH_TEXT} {ED25519}",
        False,
    ),
    (
        "a hashed host with a padding bit set in its hash",
        f"|1|{SALT_TEXT}|{_padding_bit_set(HASH_TEXT)} {ED25519}",
        False,
    ),
    ("a hashed host of an unknown kind", f"|2|{SALT_TEXT}|{HASH_TEXT} {ED25519}", False),
    # OpenSSH reads an invisible character into the host's name, which then matches no machine.
    ("a carriage return after the host", f"{HOST}\r {ED25519}", False),
    ("a byte-order mark before the host", f"\ufeff{HOST} {ED25519}", False),
    ("a zero-width space in the host", f"203.0.113\u200b.7 {ED25519}", False),
]


def _ssh_keys():
    registry = build_registry(ComputeConfiguration(), resolver=AsyncMock(), transport=AsyncMock())
    return registry.get("existing_ssh")


@pytest.mark.parametrize(
    ("line", "openssh_reads"),
    [pytest.param(line, reads, id=name) for name, line, reads in CASES],
)
def test_saving_takes_exactly_the_lines_openssh_reads(line: str, openssh_reads: bool) -> None:
    known = f"# a comment and a blank line are neither\n\n{line}\n"

    if openssh_reads:
        assert _ssh_keys().validate_secret({"known_hosts": known}, PRIVATE_KEY)["known_hosts"] == (
            known
        )
    else:
        with pytest.raises(ComputeRefusal) as refused:
            _ssh_keys().validate_secret({"known_hosts": known}, PRIVATE_KEY)
        assert (refused.value.code, refused.value.status) == ("invalid_host_keys", 422)
        assert "can't read line 3 of the verified SSH host keys" in str(refused.value)
    # A saved key shows the same: a line OpenSSH skips is counted, not shown.
    facts = ssh_key_facts({"known_hosts": known})
    assert (len(facts["host_keys"]), facts["unreadable_host_keys"]) == (
        (1, 0) if openssh_reads else (0, 1)
    )


def test_the_refusal_names_each_line_to_fix() -> None:
    good = f"203.0.113.7 {ED25519}"
    pasted = f"203.0.113.8 {ED_TYPE} {ED_BLOB[:12]}.{ED_BLOB[12:]}"

    with pytest.raises(ComputeRefusal) as one:
        _ssh_keys().validate_secret({"known_hosts": f"{good}\n{pasted}"}, PRIVATE_KEY)
    with pytest.raises(ComputeRefusal) as two:
        _ssh_keys().validate_secret(
            {"known_hosts": "\n".join([good, pasted, "# kept", pasted])}, PRIVATE_KEY
        )
    with pytest.raises(ComputeRefusal) as many:
        _ssh_keys().validate_secret({"known_hosts": "\n".join([pasted] * 7)}, PRIVATE_KEY)

    assert str(one.value) == (
        "OpenSSH can't read line 2 of the verified SSH host keys, so it would skip it. "
        "Copy each again as one known_hosts line: its host, key type and key, separated by "
        "plain spaces. OpenSSH reads Ed25519, ECDSA and RSA host keys, not DSA."
    )
    assert str(two.value).startswith(
        "OpenSSH can't read lines 2 and 4 of the verified SSH host keys, so it would skip them."
    )
    assert str(many.value).startswith("OpenSSH can't read lines 1, 2, 3, 4, 5 and 2 more of ")
