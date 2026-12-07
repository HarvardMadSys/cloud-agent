"""A sandbox digest is used only once an attestation proves who built it, from what.

Every test here runs sigstore-python's real ``Verifier``: the bundles are
signed by a Sigstore made for the test (``tests/support/sigstore_signing.py``)
and the verifier trusts that one instead of the public-good instance, so a
certificate, a signature, an inclusion proof or a checkpoint that does not
hold is refused by the same code that refuses one in production.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import httpx
import pytest
import yaml
from sigstore.verify import Verifier
from tests.support.sigstore_signing import (
    ATTESTATIONS_URL,
    BUNDLE_HOST,
    Sigstore,
    attestation_service,
    provenance_statement,
    publish_claims,
    snappy_literals,
)

from cloud_agent.providers.compute.sandbox_provenance import (
    SIGNER_REF,
    SIGNER_REPOSITORY,
    SIGNER_REPOSITORY_ID,
    SIGNER_WORKFLOW,
    ProvenanceRefused,
    SandboxProvenance,
    names_digest,
    unsnappy,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
_COMMIT = "c" * 40
_OTHER_COMMIT = "b" * 40
_DIGEST = "sha256:" + "d" * 64
_OTHER_DIGEST = "sha256:" + "e" * 64


@pytest.fixture(scope="module")
def sigstore() -> Sigstore:
    return Sigstore()


def _provenance(
    sigstore: Sigstore, tmp_path: Path, attestations: dict, **service
) -> tuple[SandboxProvenance, list[httpx.Request]]:
    transport, seen = attestation_service(attestations, **service)
    return SandboxProvenance(transport=transport, verifier=sigstore.verifier(tmp_path)), seen


def _attested(sigstore: Sigstore, digest: str = _DIGEST, commit: str = _COMMIT, **claims) -> dict:
    return sigstore.bundle(provenance_statement(digest), publish_claims(commit, **claims))


# ------------------------------------------------------------------ accepted


@pytest.mark.asyncio
async def test_the_publish_workflow_on_dev_proves_the_digest_it_built(sigstore, tmp_path):
    provenance, seen = _provenance(sigstore, tmp_path, {_DIGEST: [_attested(sigstore)]})

    await provenance.verify(_DIGEST, _COMMIT)

    listing, fetched = seen
    assert str(listing.url).startswith(ATTESTATIONS_URL + _DIGEST)
    assert listing.url.params["predicate_type"] == "provenance"
    assert listing.headers["x-github-api-version"] == "2022-11-28"
    assert fetched.url.host == BUNDLE_HOST


@pytest.mark.asyncio
async def test_a_bundle_github_lists_inline_is_verified_the_same(sigstore, tmp_path):
    provenance, seen = _provenance(
        sigstore, tmp_path, {_DIGEST: [_attested(sigstore)]}, inline=True
    )

    await provenance.verify(_DIGEST, _COMMIT)

    assert len(seen) == 1


@pytest.mark.asyncio
async def test_a_bundle_kept_where_its_address_redirects_is_verified_the_same(sigstore, tmp_path):
    """What a bundle says is verified, not where it is kept."""
    provenance, seen = _provenance(
        sigstore, tmp_path, {_DIGEST: [_attested(sigstore)]}, redirect=True
    )

    await provenance.verify(_DIGEST, _COMMIT)

    assert [request.url.path.startswith("/kept/") for request in seen[1:]] == [False, True]


@pytest.mark.asyncio
async def test_one_attestation_that_holds_is_enough(sigstore, tmp_path):
    """The same bytes published twice carry two attestations, one per commit."""
    attestations = {
        _DIGEST: [
            _attested(sigstore, commit=_OTHER_COMMIT),
            {"mediaType": "not a bundle"},
            _attested(sigstore),
        ]
    }
    provenance, _ = _provenance(sigstore, tmp_path, attestations)

    await provenance.verify(_DIGEST, _COMMIT)


@pytest.mark.asyncio
async def test_a_proven_digest_is_not_looked_up_again(sigstore, tmp_path):
    """The Hosts of one release cost GitHub's anonymous allowance one lookup."""
    provenance, seen = _provenance(sigstore, tmp_path, {_DIGEST: [_attested(sigstore)]})

    await provenance.verify(_DIGEST, _COMMIT)
    asked = len(seen)
    await provenance.verify(_DIGEST, _COMMIT)

    assert len(seen) == asked
    # What was proven is the pair: the same bytes for another commit are not.
    with pytest.raises(ProvenanceRefused):
        await provenance.verify(_DIGEST, _OTHER_COMMIT)
    assert len(seen) > asked


# ------------------------------------------------------------------- refused


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "claims",
    [
        # The commit: an image built from another commit, re-tagged.
        {"source_repository_digest": _OTHER_COMMIT},
        # The signing workflow: another file, or this one on another ref.
        {"build_signer_uri": SIGNER_WORKFLOW.replace("publish.yml", "ci.yml")},
        {"build_signer_uri": SIGNER_WORKFLOW.replace(SIGNER_REF, "refs/heads/feature")},
        {"source_repository_ref": "refs/heads/feature"},
        # The repository: a fork, or another repository by the same name.
        {
            "build_signer_uri": SIGNER_WORKFLOW.replace(SIGNER_REPOSITORY, "fork/cloud-agent"),
            "source_repository_uri": "https://github.com/fork/cloud-agent",
            "source_repository_identifier": "1",
        },
        {"source_repository_identifier": str(int(SIGNER_REPOSITORY_ID) + 1)},
        # Another repository's run of this workflow, called as a reusable one:
        # its certificate names this file as the signer and itself as the source.
        {"source_repository_uri": "https://github.com/fork/cloud-agent"},
        # The token's issuer.
        {"issuer": "https://issuer.test.invalid"},
        # A claim the certificate does not carry at all.
        {"source_repository_digest": None},
    ],
)
async def test_a_certificate_naming_anything_else_is_refused(sigstore, tmp_path, claims):
    provenance, _ = _provenance(sigstore, tmp_path, {_DIGEST: [_attested(sigstore, **claims)]})

    with pytest.raises(ProvenanceRefused) as refused:
        await provenance.verify(_DIGEST, _COMMIT)

    assert not refused.value.retryable


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("statement", "payload_type"),
    [
        # Signed, but about other bytes.
        (provenance_statement(_OTHER_DIGEST), "application/vnd.in-toto+json"),
        # Not build provenance.
        (
            provenance_statement(_DIGEST, predicateType="https://spdx.dev/Document/v2.3"),
            "application/vnd.in-toto+json",
        ),
        (provenance_statement(_DIGEST, _type="https://in-toto.io/Statement/v0.1"), None),
        (provenance_statement(_DIGEST), "application/json"),
    ],
)
async def test_a_statement_that_is_not_provenance_for_the_digest_is_refused(
    sigstore, tmp_path, statement, payload_type
):
    bundle = sigstore.bundle(
        statement,
        publish_claims(_COMMIT),
        payload_type=payload_type or "application/vnd.in-toto+json",
    )
    provenance, _ = _provenance(sigstore, tmp_path, {_DIGEST: [bundle]})

    with pytest.raises(ProvenanceRefused, match="not a provenance statement"):
        await provenance.verify(_DIGEST, _COMMIT)


@pytest.mark.asyncio
async def test_a_bundle_signed_outside_the_trusted_root_is_refused(sigstore, tmp_path):
    forged = Sigstore().bundle(provenance_statement(_DIGEST), publish_claims(_COMMIT))
    provenance, _ = _provenance(sigstore, tmp_path, {_DIGEST: [forged]})

    with pytest.raises(ProvenanceRefused, match="certificate chain"):
        await provenance.verify(_DIGEST, _COMMIT)


@pytest.mark.asyncio
async def test_a_statement_edited_after_signing_is_refused(sigstore, tmp_path):
    """Pointing a genuine attestation at other bytes breaks its signature."""
    bundle = _attested(sigstore, digest=_OTHER_DIGEST)
    bundle["dsseEnvelope"]["payload"] = base64.b64encode(
        json.dumps(provenance_statement(_DIGEST)).encode()
    ).decode()
    provenance, _ = _provenance(sigstore, tmp_path, {_DIGEST: [bundle]})

    with pytest.raises(ProvenanceRefused, match="invalid signature"):
        await provenance.verify(_DIGEST, _COMMIT)


@pytest.mark.asyncio
async def test_a_log_entry_for_another_signature_is_refused(sigstore, tmp_path):
    """The transparency log has to have seen this signature, not some other one."""
    bundle = _attested(sigstore)
    bundle["verificationMaterial"]["tlogEntries"] = _attested(sigstore)["verificationMaterial"][
        "tlogEntries"
    ]
    provenance, _ = _provenance(sigstore, tmp_path, {_DIGEST: [bundle]})

    with pytest.raises(ProvenanceRefused):
        await provenance.verify(_DIGEST, _COMMIT)


@pytest.mark.asyncio
async def test_no_attestation_is_refused_and_not_worth_retrying(sigstore, tmp_path):
    provenance, _ = _provenance(sigstore, tmp_path, {})

    with pytest.raises(ProvenanceRefused, match="no provenance attestation") as refused:
        await provenance.verify(_DIGEST, _COMMIT)

    assert not refused.value.retryable


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 429, 500, 503])
async def test_github_answering_with_an_error_is_refused_for_now(sigstore, tmp_path, status):
    transport = httpx.MockTransport(lambda request: httpx.Response(status))
    provenance = SandboxProvenance(transport=transport, verifier=sigstore.verifier(tmp_path))

    with pytest.raises(ProvenanceRefused) as refused:
        await provenance.verify(_DIGEST, _COMMIT)

    assert refused.value.retryable


@pytest.mark.asyncio
async def test_github_out_of_reach_is_refused_for_now(sigstore, tmp_path):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    provenance = SandboxProvenance(
        transport=httpx.MockTransport(refuse), verifier=sigstore.verifier(tmp_path)
    )

    with pytest.raises(ProvenanceRefused) as refused:
        await provenance.verify(_DIGEST, _COMMIT)

    assert refused.value.retryable


@pytest.mark.asyncio
async def test_a_bundle_that_cannot_be_fetched_is_refused_for_now(sigstore, tmp_path):
    listing = {"attestations": [{"bundle_url": f"https://{BUNDLE_HOST}/gone"}]}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == BUNDLE_HOST:
            return httpx.Response(503)
        return httpx.Response(200, json=listing)

    provenance = SandboxProvenance(
        transport=httpx.MockTransport(handle), verifier=sigstore.verifier(tmp_path)
    )

    with pytest.raises(ProvenanceRefused) as refused:
        await provenance.verify(_DIGEST, _COMMIT)

    assert refused.value.retryable


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item",
    [
        {"bundle_url": f"https://{BUNDLE_HOST}/garbled"},
        {"bundle_url": "http://attestations.test.invalid/plaintext"},
        {"bundle": None, "bundle_url": None},
        "not an attestation",
    ],
)
async def test_an_attestation_whose_bundle_cannot_be_read_proves_nothing(sigstore, tmp_path, item):
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == BUNDLE_HOST:
            return httpx.Response(200, content=b"\x0a\x00")
        return httpx.Response(200, json={"attestations": [item]})

    provenance = SandboxProvenance(
        transport=httpx.MockTransport(handle), verifier=sigstore.verifier(tmp_path)
    )

    with pytest.raises(ProvenanceRefused, match="could not be read") as refused:
        await provenance.verify(_DIGEST, _COMMIT)

    assert not refused.value.retryable


@pytest.mark.asyncio
async def test_sigstore_s_trusted_root_out_of_reach_is_refused_for_now(sigstore, tmp_path):
    def unreachable() -> Verifier:
        raise OSError("tuf-repo-cdn.sigstore.dev is unreachable")

    transport, _ = attestation_service({_DIGEST: [_attested(sigstore)]})
    provenance = SandboxProvenance(transport=transport, verifier=unreachable)

    with pytest.raises(ProvenanceRefused, match="trusted root") as refused:
        await provenance.verify(_DIGEST, _COMMIT)

    assert refused.value.retryable


@pytest.mark.asyncio
async def test_a_refusal_is_not_remembered(sigstore, tmp_path):
    """Only proofs are kept: an image refused once is asked about again."""
    attestations: dict = {}
    provenance, seen = _provenance(sigstore, tmp_path, attestations)
    for _ in range(2):
        with pytest.raises(ProvenanceRefused):
            await provenance.verify(_DIGEST, _COMMIT)
    assert len(seen) == 2

    attestations[_DIGEST] = [_attested(sigstore)]

    await provenance.verify(_DIGEST, _COMMIT)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("digest", "commit"),
    [("d" * 64, _COMMIT), ("sha512:" + "d" * 128, _COMMIT), (_DIGEST, "main"), (_DIGEST, "")],
)
async def test_nothing_is_asked_about_a_malformed_digest_or_commit(digest, commit):
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"asked {request.url}")

    provenance = SandboxProvenance(transport=httpx.MockTransport(unreachable))

    with pytest.raises(ProvenanceRefused):
        await provenance.verify(digest, commit)


def test_by_default_only_sigstore_s_public_good_instance_is_trusted(
    sigstore, tmp_path, monkeypatch
):
    """Production verifies against the public-good trusted root, refreshed over TUF.

    The root that ships with sigstore-python stands in for the refreshed one
    here; a bundle signed by any other Sigstore, such as the tests', fails it.
    """
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert SandboxProvenance()._verifier == Verifier.production
    production = SandboxProvenance(verifier=lambda: Verifier.production(offline=True))

    with pytest.raises(ProvenanceRefused, match="certificate chain"):
        production._verify_bundles([json.dumps(_attested(sigstore)).encode()], _DIGEST, _COMMIT)


def test_the_signer_is_the_attesting_step_of_this_repository_s_publish_workflow():
    """The identity required here and the one the workflow signs as must agree."""
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/publish.yml").read_text())
    attest = next(
        step
        for step in workflow["jobs"]["artifacts"]["steps"]
        if "actions/attest-build-provenance@" in str(step.get("uses", ""))
    )
    assert f"github.ref == '{SIGNER_REF}'" in attest["if"]
    assert (
        f"https://github.com/{SIGNER_REPOSITORY}/.github/workflows/publish.yml@{SIGNER_REF}"
    ) == SIGNER_WORKFLOW
    assert re.fullmatch(r"[0-9]+", SIGNER_REPOSITORY_ID)


# -------------------------------------------------------------- the pieces


def test_a_statement_names_its_subject_by_digest_only():
    statement = json.dumps(provenance_statement(_DIGEST)).encode()
    assert names_digest("application/vnd.in-toto+json", statement, _DIGEST)
    assert not names_digest("application/vnd.in-toto+json", statement, _OTHER_DIGEST)
    assert not names_digest("application/vnd.in-toto+json", b"not json", _DIGEST)
    assert not names_digest("application/vnd.in-toto+json", b"[]", _DIGEST)
    unnamed = provenance_statement(_DIGEST, subject=[{"name": "ghcr.io/x", "digest": "d"}])
    assert not names_digest("application/vnd.in-toto+json", json.dumps(unnamed).encode(), _DIGEST)


@pytest.mark.parametrize(
    ("packed", "plain"),
    [
        (b"\x00", b""),
        (b"\x0d\x08abc\x15\x03\x00X", b"abcabcabcabcX"),  # a copy, 1-byte offset
        (b"\x0a\x10hello\x12\x05\x00", b"hellohello"),  # a copy, 2-byte offset
        (b"\x07\x00a\x17\x01\x00\x00\x00", b"aaaaaaa"),  # an overlapping copy, 4-byte offset
        (snappy_literals(bytes(range(256)) * 300), bytes(range(256)) * 300),
    ],
)
def test_snappy_blocks_decode(packed, plain):
    assert unsnappy(packed) == plain


@pytest.mark.parametrize(
    "packed",
    [
        b"",  # no preamble
        b"\xff\xff\xff\xff\xff",  # an endless preamble
        b"\x05\x10abc",  # a literal running past the end
        b"\x04\x0d\x05\x00",  # a copy reaching before the start
        b"\x09\x08abc\x15",  # a copy cut short
        b"\x02\x08abc",  # more bytes than the preamble said
        b"\x09\x08abc",  # fewer
    ],
)
def test_malformed_snappy_blocks_are_refused(packed):
    with pytest.raises(ValueError, match="snappy"):
        unsnappy(packed)


def test_a_decoded_bundle_is_bounded():
    with pytest.raises(ValueError, match="too large"):
        unsnappy(snappy_literals(b"x" * 4096), limit=1024)
