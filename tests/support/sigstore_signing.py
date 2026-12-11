"""A Sigstore of the test's own, so the real verifier can be made to accept.

The public-good instance only signs for a real GitHub Actions run, so a test
cannot obtain an attestation it would accept. This builds the same three
authorities in memory instead (a certificate authority in Fulcio's place, a
certificate transparency log, and a transparency log in Rekor's place) and
signs DSSE bundles with them the way ``actions/attest`` does for a public
repository: a Fulcio-shaped certificate carrying the OIDC claims as extensions
and an embedded SCT, and a ``dsse`` 0.0.1 entry with its inclusion promise,
inclusion proof and signed checkpoint. ``sigstore.verify.Verifier`` given
:meth:`Sigstore.trusted_root` then checks every one of those for real.

:func:`attestation_service` serves bundles the way GitHub does: listed under
the repository's attestations API, each at a ``bundle_url`` of its own,
Snappy-compressed.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import struct
from typing import TYPE_CHECKING, Any

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID, ObjectIdentifier
from sigstore.models import TrustedRoot
from sigstore.verify import Verifier

from cloud_agent.providers.compute.sandbox_provenance import (
    SIGNER_REF,
    SIGNER_REPOSITORY,
    SIGNER_REPOSITORY_ID,
    SIGNER_WORKFLOW,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: Fulcio's certificate extensions, by the OIDC claim each carries.
FULCIO_EXTENSIONS = {
    "issuer": "1.3.6.1.4.1.57264.1.8",
    "build_signer_uri": "1.3.6.1.4.1.57264.1.9",
    "runner_environment": "1.3.6.1.4.1.57264.1.11",
    "source_repository_uri": "1.3.6.1.4.1.57264.1.12",
    "source_repository_digest": "1.3.6.1.4.1.57264.1.13",
    "source_repository_ref": "1.3.6.1.4.1.57264.1.14",
    "source_repository_identifier": "1.3.6.1.4.1.57264.1.15",
}
ATTESTATIONS_URL = f"https://api.github.com/repos/{SIGNER_REPOSITORY}/attestations/"
BUNDLE_HOST = "attestations.test.invalid"
_SCT_OID = ObjectIdentifier("1.3.6.1.4.1.11129.2.4.2")


def publish_claims(commit: str, **changes: str | None) -> dict[str, str]:
    """The claims GitHub puts in the certificate of a publish run on dev for ``commit``.

    A change set to ``None`` leaves that claim out of the certificate.
    """
    claims: dict[str, str | None] = {
        "issuer": "https://token.actions.githubusercontent.com",
        "build_signer_uri": SIGNER_WORKFLOW,
        "runner_environment": "self-hosted",
        "source_repository_uri": f"https://github.com/{SIGNER_REPOSITORY}",
        "source_repository_digest": commit,
        "source_repository_ref": SIGNER_REF,
        "source_repository_identifier": SIGNER_REPOSITORY_ID,
        **changes,
    }
    return {claim: value for claim, value in claims.items() if value is not None}


def provenance_statement(digest: str, **changes: Any) -> dict[str, Any]:
    """The in-toto statement ``actions/attest-build-provenance`` signs for an image."""
    algorithm, _, value = digest.partition(":")
    return {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [
            {"name": "ghcr.io/harvardmadsys/cloud-agent-sandbox", "digest": {algorithm: value}}
        ],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": "https://actions.github.io/buildtypes/workflow/v1",
            },
        },
        **changes,
    }


def snappy_literals(data: bytes) -> bytes:
    """``data`` in Snappy's block format, every byte a literal: valid, if not smaller."""
    output = bytearray()
    length = len(data)
    while True:
        byte, length = length & 0x7F, length >> 7
        output.append(byte | (0x80 if length else 0))
        if not length:
            break
    for start in range(0, len(data), 1 << 16):
        chunk = data[start : start + (1 << 16)]
        size = len(chunk) - 1
        if size < 60:
            output.append(size << 2)
        elif size < 1 << 8:
            output += bytes([60 << 2, size])
        else:
            output += bytes([61 << 2]) + size.to_bytes(2, "little")
        output += chunk
    return bytes(output)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _der_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _utf8_string(value: str) -> bytes:
    encoded = value.encode()
    return b"\x0c" + _der_length(len(encoded)) + encoded


def _spki(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def _key_id(key: ec.EllipticCurvePublicKey) -> bytes:
    return hashlib.sha256(_spki(key)).digest()


def _sign(key: ec.EllipticCurvePrivateKey, data: bytes) -> bytes:
    return key.sign(data, ec.ECDSA(hashes.SHA256()))


def _canonical(document: dict[str, Any]) -> bytes:
    # RFC 8785 for what is signed here: ASCII strings and integers only.
    return json.dumps(document, separators=(",", ":"), sort_keys=True).encode()


def _key_usage(*, signing: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=signing,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=not signing,
        crl_sign=not signing,
        encipher_only=False,
        decipher_only=False,
    )


class Sigstore:
    """One certificate authority, one CT log and one transparency log."""

    def __init__(self, now: dt.datetime | None = None) -> None:
        self.now = now or dt.datetime.now(dt.UTC)
        self.ca_key = ec.generate_private_key(ec.SECP384R1())
        self.ct_key = ec.generate_private_key(ec.SECP256R1())
        self.log_key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "test.invalid"),
                x509.NameAttribute(NameOID.COMMON_NAME, "test-fulcio"),
            ]
        )
        self.ca = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self.ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(self.now - dt.timedelta(days=1))
            .not_valid_after(self.now + dt.timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
            .add_extension(_key_usage(signing=False), critical=True)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self.ca_key.public_key()),
                critical=False,
            )
            .sign(self.ca_key, hashes.SHA384())
        )

    def trusted_root(self) -> dict[str, Any]:
        """The trusted root that names these three authorities and nothing else."""
        start = (self.now - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def log(key: ec.EllipticCurvePrivateKey, url: str) -> dict[str, Any]:
            public = key.public_key()
            return {
                "baseUrl": url,
                "hashAlgorithm": "SHA2_256",
                "publicKey": {
                    "rawBytes": _b64(_spki(public)),
                    "keyDetails": "PKIX_ECDSA_P256_SHA_256",
                    "validFor": {"start": start},
                },
                "logId": {"keyId": _b64(_key_id(public))},
            }

        ca = _b64(self.ca.public_bytes(serialization.Encoding.DER))
        return {
            "mediaType": "application/vnd.dev.sigstore.trustedroot+json;version=0.1",
            "tlogs": [log(self.log_key, "https://rekor.test.invalid")],
            "certificateAuthorities": [
                {
                    "subject": {"organization": "test.invalid", "commonName": "test-fulcio"},
                    "uri": "https://fulcio.test.invalid",
                    "certChain": {"certificates": [{"rawBytes": ca}]},
                    "validFor": {"start": start},
                }
            ],
            "ctlogs": [log(self.ct_key, "https://ctfe.test.invalid")],
            "timestampAuthorities": [],
        }

    def verifier(self, directory: Path) -> Callable[[], Verifier]:
        """A verifier factory trusting exactly this instance."""
        path = directory / f"trusted-root-{id(self)}.json"
        path.write_text(json.dumps(self.trusted_root()))
        return lambda: Verifier(trusted_root=TrustedRoot.from_file(str(path)))

    def _certificate(
        self, key: ec.EllipticCurvePrivateKey, claims: dict[str, str]
    ) -> x509.Certificate:
        """A Fulcio-shaped leaf whose SCT the CT log signed over its precertificate."""
        identity = claims.get("build_signer_uri", "https://test.invalid/unnamed")
        builder = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([]))
            .issuer_name(self.ca.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(self.now - dt.timedelta(minutes=1))
            .not_valid_after(self.now + dt.timedelta(minutes=10))
            .add_extension(_key_usage(signing=True), critical=True)
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CODE_SIGNING]), critical=False
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self.ca_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.SubjectAlternativeName([x509.UniformResourceIdentifier(identity)]),
                critical=True,
            )
        )
        for claim, value in claims.items():
            builder = builder.add_extension(
                x509.UnrecognizedExtension(
                    ObjectIdentifier(FULCIO_EXTENSIONS[claim]), _utf8_string(value)
                ),
                critical=False,
            )
        # RFC 6962: the SCT signs the certificate as it is without the SCT.
        tbs = builder.sign(self.ca_key, hashes.SHA256()).tbs_certificate_bytes
        timestamp = int(self.now.timestamp() * 1000)
        issuer = hashlib.sha256(_spki(self.ca_key.public_key())).digest()
        signed = (
            struct.pack("!BBQH", 0, 0, timestamp, 1)
            + issuer
            + struct.pack("!I", len(tbs))[1:]
            + tbs
            + b"\x00\x00"
        )
        signature = _sign(self.ct_key, signed)
        sct = (
            b"\x00"
            + _key_id(self.ct_key.public_key())
            + struct.pack("!QHBBH", timestamp, 0, 4, 3, len(signature))
            + signature
        )
        sct_list = struct.pack("!HH", len(sct) + 2, len(sct)) + sct
        extension = x509.UnrecognizedExtension(
            _SCT_OID, b"\x04" + _der_length(len(sct_list)) + sct_list
        )
        return builder.add_extension(extension, critical=False).sign(self.ca_key, hashes.SHA256())

    def bundle(
        self,
        statement: dict[str, Any],
        claims: dict[str, str],
        *,
        payload_type: str = "application/vnd.in-toto+json",
    ) -> dict[str, Any]:
        """A DSSE bundle over ``statement``, signed under ``claims`` and logged."""
        key = ec.generate_private_key(ec.SECP256R1())
        certificate = self._certificate(key, claims)
        payload = json.dumps(statement).encode()
        pae = b"DSSEv1 %d %s %d %s" % (
            len(payload_type),
            payload_type.encode(),
            len(payload),
            payload,
        )
        signature = _sign(key, pae)
        envelope = {
            "payload": _b64(payload),
            "payloadType": payload_type,
            "signatures": [{"sig": _b64(signature), "keyid": ""}],
        }
        pem = certificate.public_bytes(serialization.Encoding.PEM)
        body = _canonical(
            {
                "apiVersion": "0.0.1",
                "kind": "dsse",
                "spec": {
                    "envelopeHash": {
                        "algorithm": "sha256",
                        "value": hashlib.sha256(_canonical(envelope)).hexdigest(),
                    },
                    "payloadHash": {
                        "algorithm": "sha256",
                        "value": hashlib.sha256(payload).hexdigest(),
                    },
                    "signatures": [{"signature": _b64(signature), "verifier": _b64(pem)}],
                },
            }
        )
        log_id = _key_id(self.log_key.public_key())
        integrated = int(self.now.timestamp())
        promise = _canonical(
            {
                "body": _b64(body),
                "integratedTime": integrated,
                "logID": log_id.hex(),
                "logIndex": 0,
            }
        )
        # A log of one entry: its root is the entry's leaf hash.
        root = hashlib.sha256(b"\x00" + body).digest()
        note = f"rekor.test.invalid - 1\n1\n{_b64(root)}\n"
        noted = _b64(log_id[:4] + _sign(self.log_key, note.encode()))
        return {
            "mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json",
            "verificationMaterial": {
                "certificate": {
                    "rawBytes": _b64(certificate.public_bytes(serialization.Encoding.DER))
                },
                "tlogEntries": [
                    {
                        "logIndex": "0",
                        "logId": {"keyId": _b64(log_id)},
                        "kindVersion": {"kind": "dsse", "version": "0.0.1"},
                        "integratedTime": str(integrated),
                        "inclusionPromise": {
                            "signedEntryTimestamp": _b64(_sign(self.log_key, promise))
                        },
                        "inclusionProof": {
                            "logIndex": "0",
                            "rootHash": _b64(root),
                            "treeSize": "1",
                            "hashes": [],
                            "checkpoint": {"envelope": f"{note}\n— rekor.test.invalid {noted}\n"},
                        },
                        "canonicalizedBody": _b64(body),
                    }
                ],
            },
            "dsseEnvelope": envelope,
        }


def attestation_service(
    attestations: dict[str, list[dict[str, Any]]],
    *,
    inline: bool = False,
    redirect: bool = False,
    fallback: Callable[[httpx.Request], httpx.Response] | None = None,
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """GitHub's attestations API for this repository, holding ``attestations`` by digest.

    Each bundle is served at a ``bundle_url`` of its own, Snappy-compressed,
    as GitHub serves them; ``inline`` lists them in the response instead, and
    ``redirect`` has each ``bundle_url`` redirect to where the bundle is kept.
    Any other request goes to ``fallback`` (a registry, say).
    """
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        url = str(request.url.copy_with(query=None))
        if url.startswith(ATTESTATIONS_URL):
            digest = url.removeprefix(ATTESTATIONS_URL)
            if not attestations.get(digest):
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(
                200,
                json={
                    "attestations": [
                        {"repository_id": int(SIGNER_REPOSITORY_ID), "bundle": bundle}
                        if inline
                        else {
                            "repository_id": int(SIGNER_REPOSITORY_ID),
                            "bundle_url": f"https://{BUNDLE_HOST}/{digest}/{index}",
                        }
                        for index, bundle in enumerate(attestations[digest])
                    ]
                },
            )
        if request.url.host == BUNDLE_HOST:
            path = request.url.path.removeprefix("/")
            if redirect and not path.startswith("kept/"):
                return httpx.Response(
                    302, headers={"location": f"https://{BUNDLE_HOST}/kept/{path}"}
                )
            # Read when asked, not when built: a test may attest after it starts.
            digest, index = path.removeprefix("kept/").split("/")
            bundle = attestations[digest][int(index)]
            return httpx.Response(200, content=snappy_literals(json.dumps(bundle).encode()))
        if fallback is None:
            raise AssertionError(f"unexpected request {request.method} {request.url}")
        return fallback(request)

    return httpx.MockTransport(handle), seen
