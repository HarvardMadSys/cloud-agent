"""Prove a sandbox image is the one this repository's own CI built for a commit.

A Host runs the sandbox image its ``.env`` names. The publish workflow tags
each one ``sandbox-<commit>``, but a tag is a name that anyone who can write to
the package can point at other bytes, so a digest read from a tag is only as
trustworthy as everyone with that access. The workflow also attests each
sandbox's build provenance (``.github/workflows/publish.yml``, "Attest the
sandbox's build provenance"): Sigstore signs an in-toto statement naming the
image's digest with a short-lived certificate whose extensions GitHub's OIDC
token dictates (the workflow file and ref that ran, the repository, the commit
the run was started for) and records the signature in its public
transparency log. GitHub keeps the result with the repository's attestations.

:class:`SandboxProvenance` accepts a digest only when one of those attestations
verifies against Sigstore's public-good trusted root and its certificate names
:data:`SIGNER_WORKFLOW`, this repository (by name and by GitHub's id) and the
commit being deployed. Everything else refuses, and nothing falls back to the
tag: no attestation, GitHub or Sigstore out of reach, a certificate naming
another workflow, ref, repository or commit, a signature or log proof that does
not hold, or a statement that is not a provenance statement about the digest.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final

import httpx
from sigstore.models import Bundle
from sigstore.verify import Verifier, policy

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

#: The repository whose publish workflow builds the sandbox image.
SIGNER_REPOSITORY: Final = "HarvardMadSys/cloud-agent"
#: GitHub's id for it. A name can be given up and taken by another repository;
#: the id cannot.
SIGNER_REPOSITORY_ID: Final = "1318346112"
#: Only dev's copy of the workflow signs: a copy edited on another branch and
#: dispatched by hand runs with the same credentials, and a different ref.
SIGNER_REF: Final = "refs/heads/dev"
SIGNER_WORKFLOW: Final = (
    f"https://github.com/{SIGNER_REPOSITORY}/.github/workflows/publish.yml@{SIGNER_REF}"
)
_ISSUER: Final = "https://token.actions.githubusercontent.com"
_ATTESTATIONS: Final = f"https://api.github.com/repos/{SIGNER_REPOSITORY}/attestations/"
_PAYLOAD_TYPE: Final = "application/vnd.in-toto+json"
_STATEMENT_TYPE: Final = "https://in-toto.io/Statement/v1"
_PREDICATE_TYPE: Final = "https://slsa.dev/provenance/v1"
#: Attestations read for one digest: one per publish run that attested it.
_PAGE: Final = 100
#: A bundle is a few kilobytes. This bounds what reading one, and then
#: decompressing it, holds in memory.
_BUNDLE_LIMIT: Final = 1 << 20
#: Proven (digest, commit) pairs remembered, so the Hosts of one release cost
#: GitHub one lookup between them, not one each.
_REMEMBERED: Final = 64
#: Seconds a trusted root loaded over TUF is used before TUF is asked again.
#: Short, so a key Sigstore rotates in is trusted here within minutes; long
#: enough that the checks of one rollout, and their retries, share one refresh.
TRUSTED_ROOT_TTL_S: Final = 600.0
#: Ways a bundle's fetch can fail that a later attempt would fail the same way.
_SETTLED_FETCH_ERRORS: Final = (
    httpx.UnsupportedProtocol,
    httpx.TooManyRedirects,
    httpx.DecodingError,
    httpx.InvalidURL,
)
_DIGEST_RE: Final = re.compile(r"sha256:[0-9a-f]{64}")
_COMMIT_RE: Final = re.compile(r"[0-9a-f]{40}")
_REASON_LIMIT: Final = 600


class ProvenanceRefused(Exception):
    """No attestation proves the image, so nothing may run it.

    ``retryable`` marks a refusal the next attempt may not repeat: GitHub, the
    registry or Sigstore could not be reached, or answered with an error.
    """

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message[:_REASON_LIMIT])
        self.retryable = retryable


def signer_policy(commit: str) -> policy.VerificationPolicy:
    """What the signing certificate must say: the publish workflow on dev built ``commit``."""
    return policy.AllOf(
        [
            policy.OIDCIssuerV2(_ISSUER),
            policy.OIDCBuildSignerURI(SIGNER_WORKFLOW),
            policy.OIDCSourceRepositoryURI(f"https://github.com/{SIGNER_REPOSITORY}"),
            policy.OIDCSourceRepositoryIdentifier(SIGNER_REPOSITORY_ID),
            policy.OIDCSourceRepositoryRef(SIGNER_REF),
            policy.OIDCSourceRepositoryDigest(commit),
        ]
    )


def names_digest(payload_type: str, payload: bytes, digest: str) -> bool:
    """Whether a verified payload is a provenance statement whose subject is ``digest``."""
    if payload_type != _PAYLOAD_TYPE:
        return False
    try:
        statement = json.loads(payload)
    except ValueError:
        return False
    if (
        not isinstance(statement, dict)
        or statement.get("_type") != _STATEMENT_TYPE
        or statement.get("predicateType") != _PREDICATE_TYPE
        or not isinstance(statement.get("subject"), list)
    ):
        return False
    algorithm, _, value = digest.partition(":")
    return any(
        isinstance(subject, dict)
        and isinstance(subject.get("digest"), dict)
        and subject["digest"].get(algorithm) == value
        for subject in statement["subject"]
    )


@dataclass(frozen=True, slots=True)
class _Fetched:
    """One listed attestation's bundle as it was read, not yet decoded; or why it was not."""

    data: bytes | None = None
    #: Read from a ``bundle_url``, which GitHub serves Snappy-compressed.
    compressed: bool = False
    failure: str = ""
    #: The failure may not repeat: the bundle's host answered 429 or 5xx, or
    #: could not be reached.
    transient: bool = False


_UNREADABLE: Final = _Fetched(failure="an attestation's bundle could not be read")


def _varint(data: bytes) -> tuple[int, int]:
    """Snappy's preamble: the decoded length, and where the elements start."""
    value = 0
    for position, byte in enumerate(data[:5]):
        value |= (byte & 0x7F) << (7 * position)
        if not byte & 0x80:
            return value, position + 1
    raise ValueError("snappy: the length preamble is malformed")


def _little_endian(data: bytes, position: int, width: int) -> int:
    if position + width > len(data):
        raise ValueError("snappy: an element runs past the end")
    return int.from_bytes(data[position : position + width], "little")


def _element(data: bytes, position: int) -> tuple[int, int, int, int]:
    """The element at ``position``: ``(next position, literal length, copy offset, copy length)``.

    Exactly one of the two lengths is non-zero.
    """
    tag = _little_endian(data, position, 1)
    position += 1
    kind = tag & 0x03
    if kind == 0:
        length = tag >> 2
        if length >= 60:
            width = length - 59
            length = _little_endian(data, position, width)
            position += width
        return position, length + 1, 0, 0
    if kind == 1:
        offset = ((tag >> 5) << 8) | _little_endian(data, position, 1)
        return position + 1, 0, offset, 4 + ((tag >> 2) & 0x07)
    width = 2 if kind == 2 else 4
    return position + width, 0, _little_endian(data, position, width), 1 + (tag >> 2)


def unsnappy(data: bytes, *, limit: int = _BUNDLE_LIMIT) -> bytes:
    """Decode Snappy's block format, in which GitHub serves an attestation's bundle."""
    expected, position = _varint(data)
    if expected > limit:
        raise ValueError("snappy: the decoded bundle would be too large")
    output = bytearray()
    while position < len(data):
        position, literal, offset, length = _element(data, position)
        if literal:
            if position + literal > len(data):
                raise ValueError("snappy: a literal runs past the end")
            output += data[position : position + literal]
            position += literal
        else:
            if not 0 < offset <= len(output):
                raise ValueError("snappy: a copy reaches before the start")
            # Byte by byte: a copy may overlap the bytes it is producing.
            for _ in range(length):
                output.append(output[-offset])
        if len(output) > expected:
            raise ValueError("snappy: more bytes than the preamble said")
    if len(output) != expected:
        raise ValueError("snappy: fewer bytes than the preamble said")
    return bytes(output)


def _listed(response: httpx.Response, digest: str) -> list[object]:
    """The attestations GitHub's answer lists for ``digest``. Refuses when it lists none."""
    if response.status_code == 404:
        raise ProvenanceRefused(f"{SIGNER_REPOSITORY} keeps no provenance attestation for {digest}")
    if response.status_code != 200:
        # 403 included: it is how GitHub says the anonymous allowance is spent.
        raise ProvenanceRefused(
            f"GitHub answered {response.status_code} for {digest}'s attestations",
            retryable=True,
        )
    try:
        answer = response.json()
    except ValueError:
        answer = None
    listed = answer.get("attestations") if isinstance(answer, dict) else None
    if not isinstance(listed, list):
        # Not GitHub's documented answer. Asking again would get the same one.
        raise ProvenanceRefused(
            f"GitHub's answer for {digest}'s attestations is not the list its API documents"
        )
    if not listed:
        raise ProvenanceRefused(f"{SIGNER_REPOSITORY} keeps no provenance attestation for {digest}")
    return listed


def _refusal(
    verifier: Verifier, expected: policy.VerificationPolicy, fetched: _Fetched, digest: str
) -> str | None:
    """Why one bundle proves nothing about ``digest``; ``None`` when it proves it."""
    if fetched.data is None:
        return fetched.failure
    try:
        raw = unsnappy(fetched.data) if fetched.compressed else fetched.data
    except ValueError as exc:
        return f"an attestation's bundle could not be read ({exc})"
    try:
        payload_type, payload = verifier.verify_dsse(Bundle.from_json(raw), expected)
    except Exception as exc:
        # A refusal, never a reason to look elsewhere: whatever went wrong,
        # this bundle proves nothing.
        return str(exc) or type(exc).__name__
    if names_digest(payload_type, payload, digest):
        return None
    return "its statement is not a provenance statement about this digest"


class SandboxProvenance:
    """Checks a sandbox digest's attestations, and remembers the pairs it proved.

    Callers that ask about the same pair while it is being checked wait for
    that check instead of starting their own, so the Hosts of a release
    deploying at once cost GitHub one lookup, as they do one after another.
    """

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        verifier: Callable[[], Verifier] = Verifier.production,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._transport = transport
        # Sigstore's production trusted root, refreshed over TUF at most every
        # TRUSTED_ROOT_TTL_S: the keys it names rotate, and a stale copy
        # refuses what a new one signed.
        self._load_root = verifier
        self._clock = clock
        self._root: tuple[float, Verifier] | None = None
        # Checks verify in worker threads; one of them at a time loads the root.
        self._root_lock = threading.Lock()
        self._checking: dict[tuple[str, str], asyncio.Task[None]] = {}
        self._proven: OrderedDict[tuple[str, str], None] = OrderedDict()

    async def verify(self, digest: str, commit: str) -> None:
        """Return once an attestation proves ``digest`` was built from ``commit``.

        Raises :class:`ProvenanceRefused` otherwise.
        """
        if not _DIGEST_RE.fullmatch(digest) or not _COMMIT_RE.fullmatch(commit):
            raise ProvenanceRefused(
                "A sandbox digest is proven only for a sha256 digest and a commit"
            )
        key = (digest, commit)
        if key in self._proven:
            self._proven.move_to_end(key)
            return
        loop = asyncio.get_running_loop()
        check = self._checking.get(key)
        # A check is awaited on the loop that started it. Another loop, such
        # as a test's own, starts its own.
        if check is None or check.get_loop() is not loop:
            check = loop.create_task(self._check(digest, commit))
            self._checking[key] = check
            check.add_done_callback(partial(self._forget, key))
        # Shielded: a caller that goes away does not cancel the check the
        # others are waiting for.
        await asyncio.shield(check)

    def _forget(self, key: tuple[str, str], check: asyncio.Task[None]) -> None:
        if self._checking.get(key) is check:
            del self._checking[key]
        if not check.cancelled():
            # Retrieved here too: every caller may have gone before it ended.
            check.exception()

    async def _check(self, digest: str, commit: str) -> None:
        bundles = await self._bundles(digest)
        # Blocking: refreshing the trusted root is network I/O, and decoding
        # and verifying bundles is CPU work the event loop must not wait on.
        await asyncio.to_thread(self._verify_bundles, bundles, digest, commit)
        self._proven[(digest, commit)] = None
        while len(self._proven) > _REMEMBERED:
            self._proven.popitem(last=False)

    async def _bundles(self, digest: str) -> list[_Fetched]:
        """Every provenance bundle GitHub keeps for ``digest``, read but not yet decoded."""
        try:
            async with httpx.AsyncClient(timeout=15.0, transport=self._transport) as client:
                response = await client.get(
                    _ATTESTATIONS + digest,
                    params={"per_page": _PAGE, "predicate_type": "provenance"},
                    headers={
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                    },
                )
                listed = _listed(response, digest)
                return [await self._bundle(client, item) for item in listed[:_PAGE]]
        except httpx.HTTPError as exc:
            raise ProvenanceRefused(
                f"{digest}'s attestations could not be read from GitHub ({type(exc).__name__})",
                retryable=True,
            ) from None

    @staticmethod
    async def _bundle(client: httpx.AsyncClient, item: object) -> _Fetched:
        """One attestation's bundle: given inline, or at its own address, compressed.

        A bundle that cannot be fetched is one reason among the others', not
        the end of the check: another attestation may still prove the digest.
        """
        if not isinstance(item, dict):
            return _UNREADABLE
        inline = item.get("bundle")
        if isinstance(inline, dict):
            return _Fetched(json.dumps(inline).encode())
        url = item.get("bundle_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            return _UNREADABLE
        try:
            # Redirects are followed, as `gh attestation verify` follows them:
            # what a bundle says is verified, not where it is kept. Unencoded,
            # so the bytes counted are the bytes held.
            async with client.stream(
                "GET", url, follow_redirects=True, headers={"Accept-Encoding": "identity"}
            ) as response:
                status = response.status_code
                if status != 200:
                    return _Fetched(
                        failure=f"an attestation's bundle answered {status}",
                        transient=status == 429 or status >= 500,
                    )
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) > _BUNDLE_LIMIT:
                        return _Fetched(failure="an attestation's bundle is too large to be one")
        except _SETTLED_FETCH_ERRORS as exc:
            return _Fetched(
                failure=f"an attestation's bundle could not be read ({type(exc).__name__})"
            )
        except httpx.TransportError as exc:
            return _Fetched(
                failure=f"an attestation's bundle could not be fetched ({type(exc).__name__})",
                transient=True,
            )
        return _Fetched(bytes(data), compressed=True)

    def _verifier(self) -> Verifier:
        """A verifier trusting the root loaded within :data:`TRUSTED_ROOT_TTL_S`, or a fresh one."""
        with self._root_lock:
            now = self._clock()
            if self._root is None or now - self._root[0] >= TRUSTED_ROOT_TTL_S:
                try:
                    self._root = (now, self._load_root())
                except Exception as exc:
                    raise ProvenanceRefused(
                        f"Sigstore's trusted root could not be loaded ({type(exc).__name__})",
                        retryable=True,
                    ) from None
            return self._root[1]

    def _verify_bundles(self, bundles: list[_Fetched], digest: str, commit: str) -> None:
        """Accept if any bundle verifies under :func:`signer_policy` and names ``digest``.

        A refusal is retryable only when a bundle could not be fetched for a
        reason that may pass: that bundle might have been the proof.
        """
        verifier = self._verifier()
        expected = signer_policy(commit)
        reasons: list[str] = []
        for fetched in bundles:
            reason = _refusal(verifier, expected, fetched, digest)
            if reason is None:
                return
            reasons.append(reason)
        logger.warning(
            "sandbox image provenance refused",
            extra={
                "event": "compute_sandbox_provenance_refused",
                "digest": digest,
                "commit": commit,
                "reasons": reasons,
            },
        )
        raise ProvenanceRefused(
            f"No attestation from {SIGNER_WORKFLOW} proves {digest} was built from {commit}: "
            + "; ".join(reasons),
            retryable=any(fetched.transient for fetched in bundles),
        )


__all__ = [
    "SIGNER_REF",
    "SIGNER_REPOSITORY",
    "SIGNER_REPOSITORY_ID",
    "SIGNER_WORKFLOW",
    "TRUSTED_ROOT_TTL_S",
    "ProvenanceRefused",
    "SandboxProvenance",
    "names_digest",
    "signer_policy",
    "unsnappy",
]
