"""Saving takes exactly the verified host-key lines OpenSSH reads.

Saving read each known_hosts line with cryptography, which decodes base64
leniently, splits fields at any whitespace and loads key types OpenSSH 10 no
longer reads, and it let any marker through. So a pasted key with a stray
character, a non-breaking space copied from a web page, an unknown marker, a
DSA key or an RSA key under 1024 bits was saved, yet OpenSSH, which setup and
every server connection run, skipped the line: it verified no machine. Each
verdict below is OpenSSH 10.0p2's, the client in the control-plane image, as
``ssh-keygen -l -F`` reported it for the line's host and a line of the same kind.
A few lines OpenSSH reads are still refused, because cryptography, which loads
the keys, refuses them: the refusal says so, rather than blaming the line.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.serialization import SSHCertificateBuilder, SSHCertificateType

from cloud_agent.domain.compute import ComputeRefusal, ssh_key_facts
from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent_shared.ssh_access import host_key_fingerprint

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


def _raw(private_key: ed25519.Ed25519PrivateKey) -> bytes:
    return private_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )


ED25519 = _openssh(ed25519.Ed25519PrivateKey.generate().public_key())
ED_TYPE, ED_BLOB = ED25519.split()
ECDSA = _openssh(ec.generate_private_key(ec.SECP256R1()).public_key())
EC_TYPE, EC_BLOB = ECDSA.split()
RSA_BLOB = _rsa(2048).split()[1]
RAW_ED25519 = _raw(ed25519.Ed25519PrivateKey.generate())


def _security_key(application: bytes) -> str:
    return _key("sk-ssh-ed25519@openssh.com", _string(RAW_ED25519), _string(application))


EC_POINT = (
    ec.generate_private_key(ec.SECP256R1())
    .public_key()
    .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
)
COMPRESSED_EC_POINT = (
    ec.generate_private_key(ec.SECP256R1())
    .public_key()
    .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
)
# HOST as ``ssh-keygen -H`` hashes it: |1|salt|hash.
SALT = bytes(range(20))
SALT_TEXT = base64.b64encode(SALT).decode()
HASH_TEXT = base64.b64encode(hmac.new(SALT, HOST.encode(), hashlib.sha1).digest()).decode()

DSA = _key("ssh-dss", *(_mpint(value) for value in (23, 11, 4, 9)))
CA = ed25519.Ed25519PrivateKey.generate()


def _certificate(public_key) -> str:
    """A host certificate for HOST, signed by CA as ``ssh-keygen -s`` signs one."""
    return (
        SSHCertificateBuilder()
        .public_key(public_key)
        .serial(1)
        .type(SSHCertificateType.HOST)
        .key_id(b"web-1")
        .valid_principals([HOST.encode()])
        .valid_after(0)
        .valid_before(2**64 - 1)
        .sign(CA)
        .public_bytes()
        .decode()
    )


def _signature_broken(certificate: str) -> str:
    key_type, blob = certificate.split()
    raw = bytearray(base64.b64decode(blob))
    raw[-1] ^= 1
    return f"{key_type} {base64.b64encode(bytes(raw)).decode()}"


def _hand_signed(key_type: str, key: bytes, ca: bytes, sign) -> str:
    """A host certificate for HOST built field by field: key's fields, signed by sign as ca."""
    body = (
        _string(key_type.encode())
        + _string(bytes(32))  # nonce
        + key
        + struct.pack(">QI", 1, 2)  # serial, host certificate
        + _string(b"web-1")
        + _string(_string(HOST.encode()))
        + struct.pack(">QQ", 0, 2**64 - 1)
        + _string(b"") * 3  # critical options, extensions, reserved
        + _string(ca)
    )
    return f"{key_type} {base64.b64encode(body + _string(sign(body))).decode()}"


SECURITY_CA = ed25519.Ed25519PrivateKey.generate()


def _security_key_signature(body: bytes) -> bytes:
    """How a security key signs: its application's and the body's SHA-256, flags and a counter."""
    flags_counter = b"\x01" + struct.pack(">I", 7)
    signed = hashlib.sha256(b"ssh:").digest() + flags_counter + hashlib.sha256(body).digest()
    signature = _string(SECURITY_CA.sign(signed)) + flags_counter
    return _string(b"sk-ssh-ed25519@openssh.com") + signature


CERTIFIED = _openssh(ed25519.Ed25519PrivateKey.generate().public_key())
ED_CERTIFICATE = _certificate(serialization.load_ssh_public_key(CERTIFIED.encode()))
RSA_CERTIFICATE = _certificate(rsa.RSAPublicNumbers(65537, (1 << 2047) | 1).public_key())
SECURITY_KEY_CERTIFICATE = _hand_signed(
    "sk-ssh-ed25519-cert-v01@openssh.com",
    _string(RAW_ED25519) + _string(b"ssh:"),
    _string(b"ssh-ed25519") + _string(_raw(CA)),
    lambda body: _string(b"ssh-ed25519") + _string(CA.sign(body)),
)
SIGNED_BY_SECURITY_KEY = _hand_signed(
    "ssh-ed25519-cert-v01@openssh.com",
    _string(RAW_ED25519),
    _string(b"sk-ssh-ed25519@openssh.com") + _string(_raw(SECURITY_CA)) + _string(b"ssh:"),
    _security_key_signature,
)
PASTED = f"203.0.113.8 {ED_TYPE} {ED_BLOB[:12]}.{ED_BLOB[12:]}"
DAMAGED = "its key has a missing, extra or changed character"
UNLOADABLE = "Cloud Agent can't load this kind of key, though OpenSSH may read it"
INVISIBLE = "it holds a non-breaking space or another invisible character"
MARKER = "its marker is neither @cert-authority nor @revoked"
HASHED = "its hashed host is not in the form ssh-keygen -H writes"

# Each line, and why OpenSSH skips it: None for a line it reads.
CASES = [
    ("an Ed25519 key", f"{HOST} {ED25519}", None),
    ("an ECDSA key for two hosts, with a comment", f"web,[web]:2222 {ECDSA} web-1", None),
    ("an RSA key of 3072 bits", f"{HOST} {_rsa(3072)}", None),
    ("an RSA key of 1024 bits", f"{HOST} {_rsa(1024)}", None),
    ("an RSA key of 16384 bits", f"{HOST} {_rsa(16384)}", None),
    ("an RSA key typed rsa-sha2-256", f"{HOST} rsa-sha2-256 {RSA_BLOB}", None),
    ("an RSA key typed rsa-sha2-512", f"{HOST} rsa-sha2-512 {RSA_BLOB}", None),
    ("a hashed host name", f"|1|{SALT_TEXT}|{HASH_TEXT} {ED25519}", None),
    ("a certificate authority", f"@cert-authority *.example.org {ED25519}", None),
    ("a revoked key", f"@revoked {HOST} {ED25519}", None),
    ("a security key", f"{HOST} {_security_key(b'ssh:')}", None),
    (
        "an ECDSA security key",
        f"{HOST} "
        + _key(
            "sk-ecdsa-sha2-nistp256@openssh.com",
            _string(b"nistp256"),
            _string(EC_POINT),
            _string(b"ssh:"),
        ),
        None,
    ),
    ("a host certificate", f"{HOST} {ED_CERTIFICATE}", None),
    (
        "an RSA certificate typed rsa-sha2-512-cert",
        f"{HOST} rsa-sha2-512-cert-v01@openssh.com {RSA_CERTIFICATE.split()[1]}",
        None,
    ),
    ("tabs between the fields", f"{HOST}\t{ED_TYPE}\t{ED_BLOB}", None),
    ("spaces and a tab before the host", f"  \t{HOST} {ED25519}", None),
    ("a Windows line ending", f"{HOST} {ED25519}\r", None),
    # OpenSSH's base64 skips ASCII whitespace other than the field separators.
    ("a vertical tab inside the key", f"{HOST} {ED_TYPE} {ED_BLOB[:10]}\v{ED_BLOB[10:]}", None),
    ("a stray character in the key", f"{HOST} {ED_TYPE} {ED_BLOB[:12]}.{ED_BLOB[12:]}", DAMAGED),
    # As copied from a web page or a chat message.
    ("a non-breaking space before the key", f"{HOST} {ED_TYPE}\u00a0{ED_BLOB}", INVISIBLE),
    ("a non-breaking space after the host", f"{HOST}\u00a0{ED25519}", INVISIBLE),
    ("a form feed between two lines", f"198.51.100.1 {ED25519}\f{HOST} {ED25519}", DAMAGED),
    (
        "a line separator between two lines",
        f"198.51.100.1 {ED25519}\u2028{HOST} {ED25519}",
        INVISIBLE,
    ),
    ("an unknown marker", f"@trusted {HOST} {ED25519}", MARKER),
    ("a marker in capitals", f"@REVOKED {HOST} {ED25519}", MARKER),
    ("two markers", f"@revoked @cert-authority *.example.org {ED25519}", "more than one marker"),
    ("a DSA key", f"{HOST} {DSA}", "OpenSSH 10 reads no DSA keys"),
    ("a key type OpenSSH does not know", f"{HOST} RSA {RSA_BLOB}", "its key type is not one"),
    ("an RSA key of 768 bits", f"{HOST} {_rsa(768)}", "its RSA key has 768 bits"),
    ("an RSA key of 16385 bits", f"{HOST} {_rsa(16385)}", "its RSA key has 16385 bits"),
    ("a blob that names another type", f"{HOST} ssh-rsa {ED_BLOB}", "not of the type ssh-rsa"),
    (
        "data after the key",
        f"{HOST} {ED_TYPE} " + base64.b64encode(base64.b64decode(ED_BLOB) + _string(b"X")).decode(),
        DAMAGED,
    ),
    ("base64 without its padding", f"{HOST} {EC_TYPE} {EC_BLOB.rstrip('=')}", DAMAGED),
    ("a padding bit set in the key", f"{HOST} {EC_TYPE} {_padding_bit_set(EC_BLOB)}", DAMAGED),
    ("extra padding after the key", f"{HOST} {ED_TYPE} {ED_BLOB}==", DAMAGED),
    ("a comment glued to the key", f"{HOST} {ED25519}#web-1", DAMAGED),
    ("a cut-off key", f"{HOST} {ED_TYPE} {ED_BLOB[:-4]}", DAMAGED),
    (
        "an ECDSA key with a compressed point",
        f"{HOST} "
        + _key("ecdsa-sha2-nistp256", _string(b"nistp256"), _string(COMPRESSED_EC_POINT)),
        DAMAGED,
    ),
    ("no key", f"{HOST} ssh-ed25519", "it needs a host, a key type and a key"),
    (
        "a certificate whose signature does not verify",
        f"{HOST} {_signature_broken(ED_CERTIFICATE)}",
        "its certificate's signature does not verify",
    ),
    (
        "a certificate for an RSA key of 768 bits",
        f"{HOST} {_certificate(rsa.RSAPublicNumbers(65537, (1 << 767) | 1).public_key())}",
        "its RSA key has 768 bits",
    ),
    (
        "a hashed host with a stray character in its salt",
        f"|1|{SALT_TEXT[:5]}.{SALT_TEXT[5:]}|{HASH_TEXT} {ED25519}",
        HASHED,
    ),
    (
        "a hashed host with a padding bit set in its hash",
        f"|1|{SALT_TEXT}|{_padding_bit_set(HASH_TEXT)} {ED25519}",
        HASHED,
    ),
    ("a hashed host of an unknown kind", f"|2|{SALT_TEXT}|{HASH_TEXT} {ED25519}", HASHED),
    # OpenSSH reads an invisible character into the host's name, which then matches no machine.
    ("a carriage return after the host", f"{HOST}\r {ED25519}", INVISIBLE),
    ("a byte-order mark before the host", f"\ufeff{HOST} {ED25519}", INVISIBLE),
    ("a zero-width space in the host", f"203.0.113\u200b.7 {ED25519}", INVISIBLE),
]
# Lines OpenSSH reads, as ssh-keygen -l -F showed, that cryptography refuses.
UNLOADABLE_CASES = [
    ("a security key whose application is not ssh:", f"{HOST} {_security_key(b'web:')}"),
    ("a security-key certificate", f"{HOST} {SECURITY_KEY_CERTIFICATE}"),
    ("a certificate a security key signed", f"{HOST} {SIGNED_BY_SECURITY_KEY}"),
]


def _ssh_keys():
    registry = build_registry(ComputeConfiguration(), resolver=AsyncMock(), transport=AsyncMock())
    return registry.get("existing_ssh")


def _save(known_hosts: str) -> dict:
    return _ssh_keys().validate_secret({"known_hosts": known_hosts}, PRIVATE_KEY)


@pytest.mark.parametrize(
    ("line", "reason"),
    [pytest.param(line, reason, id=name) for name, line, reason in CASES],
)
def test_saving_takes_exactly_the_lines_openssh_reads(line: str, reason: str | None) -> None:
    known = f"# a comment and a blank line are neither\n\n{line}\n"

    if reason is None:
        assert _save(known)["known_hosts"] == known
    else:
        with pytest.raises(ComputeRefusal) as refused:
            _save(known)
        assert (refused.value.code, refused.value.status) == ("invalid_host_keys", 422)
        assert str(refused.value).startswith(
            "OpenSSH can't read line 3 of the verified SSH host keys, so it would skip it: "
        )
        assert reason in str(refused.value)
    # A saved key shows the same: a line OpenSSH skips is counted, not shown.
    facts = ssh_key_facts({"known_hosts": known})
    assert (len(facts["host_keys"]), facts["unreadable_host_keys"]) == (
        (1, 0) if reason is None else (0, 1)
    )


@pytest.mark.parametrize("line", [pytest.param(line, id=name) for name, line in UNLOADABLE_CASES])
def test_a_key_openssh_reads_but_cloud_agent_cannot_load_is_refused_as_such(line: str) -> None:
    known = f"{HOST} {ED25519}\n# a comment\n{line}\n"

    with pytest.raises(ComputeRefusal) as refused:
        _save(known)

    assert str(refused.value) == (
        f"Line 3 of the verified SSH host keys can't be saved: {UNLOADABLE}."
    )
    # Nor is it counted among the lines OpenSSH skips: OpenSSH may read it.
    facts = ssh_key_facts({"known_hosts": known})
    assert (len(facts["host_keys"]), facts["unreadable_host_keys"]) == (1, 0)


def test_the_refusal_says_why_it_skips_each_line() -> None:
    with pytest.raises(ComputeRefusal) as two:
        _save("\n".join([f"{HOST} {ED25519}", PASTED, "# kept", f"203.0.113.9 {DSA}"]))
    with pytest.raises(ComputeRefusal) as four:
        _save("\n".join([PASTED] * 4))
    with pytest.raises(ComputeRefusal) as five:
        _save("\n".join([PASTED] * 5))
    with pytest.raises(ComputeRefusal) as unloadable:
        _save("\n".join([PASTED, f"{HOST} {SECURITY_KEY_CERTIFICATE}"]))

    assert str(two.value) == (
        "OpenSSH can't read 2 lines of the verified SSH host keys, so it would skip them. "
        f"Line 2: {DAMAGED}. Line 4: OpenSSH 10 reads no DSA keys."
    )
    assert str(four.value).endswith(f"Line 3: {DAMAGED}. 1 more line can't be read either.")
    assert str(five.value).endswith(f"Line 3: {DAMAGED}. 2 more lines can't be read either.")
    # A key OpenSSH may read is not one it skips.
    assert str(unloadable.value) == (
        "2 lines of the verified SSH host keys can't be saved. "
        f"Line 1: {DAMAGED}. Line 2: {UNLOADABLE}."
    )


def test_a_saved_list_is_kept_however_its_lines_end() -> None:
    saved = {"known_hosts": f"{HOST} {ED25519}\n{PASTED}\n"}
    # As a script might send it back: Windows line endings, no final newline.
    sent_back = f"\r\n{HOST} {ED25519}\r\n  {PASTED}"

    kept = _ssh_keys().validate_secret(
        {"known_hosts": sent_back}, PRIVATE_KEY, saved_configuration=saved
    )
    with pytest.raises(ComputeRefusal) as changed:
        _ssh_keys().validate_secret(
            {"known_hosts": f"{sent_back}\n# reviewed"}, PRIVATE_KEY, saved_configuration=saved
        )

    assert kept["known_hosts"] == sent_back
    assert "can't read line 3 of the verified SSH host keys" in str(changed.value)


def test_each_key_shows_the_type_and_fingerprint_ssh_keygen_prints() -> None:
    facts = ssh_key_facts(
        {
            "known_hosts": f"{HOST} rsa-sha2-256 {RSA_BLOB}\n"
            f"@cert-authority *.example.org {ED_CERTIFICATE}"
        }
    )

    assert facts["host_keys"] == [
        {
            "hosts": [HOST],
            "type": "ssh-rsa",
            "fingerprint": host_key_fingerprint(RSA_BLOB),
            "marker": None,
        },
        # A certificate, by the key it certifies.
        {
            "hosts": ["*.example.org"],
            "type": "ssh-ed25519-cert-v01@openssh.com",
            "fingerprint": host_key_fingerprint(CERTIFIED.split()[1]),
            "marker": "@cert-authority",
        },
    ]
