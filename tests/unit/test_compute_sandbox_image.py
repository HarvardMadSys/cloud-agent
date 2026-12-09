"""Looking up, and pinning, the sandbox image the release pipeline published for a commit.

The registry is GHCR's behaviour in miniature; the attestations are signed by
the test's own Sigstore and checked by sigstore-python's real verifier (see
``test_compute_sandbox_provenance.py``).
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.sigstore_signing import (
    Sigstore,
    attestation_service,
    provenance_statement,
    publish_claims,
)

from cloud_agent.providers.compute.sandbox_image import (
    DEFAULT_SANDBOX_IMAGE_REPOSITORY,
    find_published_sandbox_image,
    pin_sandbox_image,
    sandbox_image_repository,
)
from cloud_agent.providers.compute.sandbox_provenance import ProvenanceRefused, SandboxProvenance

if TYPE_CHECKING:
    from collections.abc import Callable

_SANDBOX_HOST = Path(__file__).resolve().parents[2] / "deploy/host/sandbox_host.sh"
_COMMIT = "e" * 40
_OTHER_COMMIT = "f" * 40
_DIGEST = "sha256:" + "d" * 64
_TAG = f"sandbox-{_COMMIT}"


@pytest.fixture(scope="module")
def sigstore() -> Sigstore:
    return Sigstore()


def _registry(
    *,
    tag: str = _TAG,
    tag_status: int = 200,
    digest: str = _DIGEST,
    realm: str = "https://ghcr.io/token",
    token: dict[str, Any] | None = None,
) -> tuple[Callable[[httpx.Request], httpx.Response], list[httpx.Request]]:
    """A registry that challenges anonymous readers, like GHCR.

    ``token`` is how it answers a request for an anonymous token.
    """
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/token":
            assert (
                request.url.params["scope"] == "repository:harvardmadsys/cloud-agent-sandbox:pull"
            )
            return httpx.Response(**(token or {"status_code": 200, "json": {"token": "anonymous"}}))
        assert request.url.path == (f"/v2/harvardmadsys/cloud-agent-sandbox/manifests/{tag}")
        if request.headers.get("authorization") != "Bearer anonymous":
            return httpx.Response(
                401,
                headers={
                    "www-authenticate": f'Bearer realm="{realm}",'
                    'service="ghcr.io",'
                    'scope="repository:harvardmadsys/cloud-agent-sandbox:pull"'
                },
            )
        return httpx.Response(tag_status, headers={"docker-content-digest": digest})

    return handle, seen


def _published(
    sigstore: Sigstore,
    tmp_path: Path,
    *,
    attested_for: str | None = _COMMIT,
    **registry: Any,
) -> tuple[httpx.MockTransport, SandboxProvenance, list[httpx.Request]]:
    """The registry, and GitHub holding the publish workflow's attestation for its digest."""
    handle, seen = _registry(**registry)
    attestations = (
        {}
        if attested_for is None
        else {
            _DIGEST: [sigstore.bundle(provenance_statement(_DIGEST), publish_claims(attested_for))]
        }
    )
    transport, _ = attestation_service(attestations, fallback=handle)
    return (
        transport,
        SandboxProvenance(transport=transport, verifier=sigstore.verifier(tmp_path)),
        seen,
    )


def _nothing_asked() -> SandboxProvenance:
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"asked {request.url}")

    return SandboxProvenance(transport=httpx.MockTransport(unreachable))


# ------------------------------------------------- automatic setup's lookup


@pytest.mark.asyncio
async def test_the_published_image_is_pinned_by_digest(sigstore, tmp_path):
    transport, provenance, seen = _published(sigstore, tmp_path)

    image = await find_published_sandbox_image(
        _COMMIT,
        repository=DEFAULT_SANDBOX_IMAGE_REPOSITORY,
        transport=transport,
        provenance=provenance,
    )

    assert image == f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@{_DIGEST}"
    assert [request.method for request in seen] == ["HEAD", "GET", "HEAD"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "attested_for",
    [
        # The tag was moved to an image another commit's run published.
        _OTHER_COMMIT,
        # Or to one nothing attested at all.
        None,
    ],
)
async def test_a_published_image_nothing_proves_builds_on_the_host(
    sigstore, tmp_path, attested_for
):
    transport, provenance, _ = _published(sigstore, tmp_path, attested_for=attested_for)

    assert (
        await find_published_sandbox_image(
            _COMMIT,
            repository=DEFAULT_SANDBOX_IMAGE_REPOSITORY,
            transport=transport,
            provenance=provenance,
        )
        is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "registry",
    [
        {"tag_status": 404},
        {"digest": "sha256:short"},
    ],
)
async def test_an_unpublished_commit_builds_on_the_host(registry):
    handle, _ = _registry(**registry)

    assert (
        await find_published_sandbox_image(
            _COMMIT,
            repository=DEFAULT_SANDBOX_IMAGE_REPOSITORY,
            transport=httpx.MockTransport(handle),
            provenance=_nothing_asked(),
        )
        is None
    )


@pytest.mark.asyncio
async def test_an_unreachable_registry_builds_on_the_host():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    assert (
        await find_published_sandbox_image(
            _COMMIT,
            repository=DEFAULT_SANDBOX_IMAGE_REPOSITORY,
            transport=httpx.MockTransport(refuse),
            provenance=_nothing_asked(),
        )
        is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("commit", "repository"),
    [
        (_COMMIT, ""),
        (_COMMIT, "cloud-agent-sandbox"),
        ("not-a-commit", DEFAULT_SANDBOX_IMAGE_REPOSITORY),
    ],
)
async def test_nothing_is_asked_without_a_registry_or_a_commit(commit, repository):
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"asked {request.url}")

    assert (
        await find_published_sandbox_image(
            commit,
            repository=repository,
            transport=httpx.MockTransport(unreachable),
            provenance=_nothing_asked(),
        )
        is None
    )


def test_the_repository_is_configurable_and_can_be_turned_off(monkeypatch):
    monkeypatch.delenv("AGENT_COMPUTE_SANDBOX_IMAGE_REPOSITORY", raising=False)
    assert sandbox_image_repository() == DEFAULT_SANDBOX_IMAGE_REPOSITORY
    monkeypatch.setenv("AGENT_COMPUTE_SANDBOX_IMAGE_REPOSITORY", "registry.example.org/sandbox")
    assert sandbox_image_repository() == "registry.example.org/sandbox"
    monkeypatch.setenv("AGENT_COMPUTE_SANDBOX_IMAGE_REPOSITORY", "")
    assert sandbox_image_repository() == ""


# ------------------------------------------------------ what a Host deploys


@pytest.mark.asyncio
async def test_a_deployment_s_tag_becomes_the_digest_proven_for_its_commit(sigstore, tmp_path):
    transport, provenance, seen = _published(sigstore, tmp_path)

    pinned = await pin_sandbox_image(
        f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}:{_TAG}",
        _COMMIT,
        transport=transport,
        provenance=provenance,
    )

    assert pinned == f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@{_DIGEST}"
    assert [request.method for request in seen] == ["HEAD", "GET", "HEAD"]


@pytest.mark.asyncio
async def test_a_named_digest_is_proven_without_asking_the_registry(sigstore, tmp_path):
    transport, provenance, seen = _published(sigstore, tmp_path)

    pinned = await pin_sandbox_image(
        f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@{_DIGEST}",
        _COMMIT,
        transport=transport,
        provenance=provenance,
    )

    assert pinned == f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@{_DIGEST}"
    assert seen == []


@pytest.mark.asyncio
@pytest.mark.parametrize("attested_for", [_OTHER_COMMIT, None])
async def test_a_tag_naming_an_unproven_image_is_refused_not_passed_on(
    sigstore, tmp_path, attested_for
):
    """Whatever the tag names now, the Host gets it only if it is this commit's build."""
    transport, provenance, _ = _published(sigstore, tmp_path, attested_for=attested_for)

    with pytest.raises(ProvenanceRefused) as refused:
        await pin_sandbox_image(
            f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}:{_TAG}",
            _COMMIT,
            transport=transport,
            provenance=provenance,
        )

    assert not refused.value.retryable


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("registry", "retryable"),
    [
        ({"tag_status": 404}, False),
        ({"digest": "sha256:short"}, False),
        ({"tag_status": 503}, True),
    ],
)
async def test_a_tag_the_registry_cannot_resolve_is_refused(registry, retryable):
    handle, _ = _registry(**registry)

    with pytest.raises(ProvenanceRefused) as refused:
        await pin_sandbox_image(
            f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}:{_TAG}",
            _COMMIT,
            transport=httpx.MockTransport(handle),
            provenance=_nothing_asked(),
        )

    assert refused.value.retryable is retryable


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("registry", "retryable"),
    [
        ({"token": {"status_code": 503}}, True),
        ({"token": {"status_code": 429}}, True),
        ({"token": {"status_code": 401}}, False),
        ({"token": {"status_code": 403}}, False),
        # An answer that is not the documented one is the same answer next time.
        ({"token": {"status_code": 200, "content": b"not json"}}, False),
        ({"token": {"status_code": 200, "json": ["anonymous"]}}, False),
        ({"token": {"status_code": 200, "json": {}}}, False),
        ({"realm": "https://[::1/token"}, False),
    ],
)
async def test_a_registry_that_gives_no_anonymous_token_refuses_the_deploy(registry, retryable):
    handle, _ = _registry(**registry)

    with pytest.raises(ProvenanceRefused) as refused:
        await pin_sandbox_image(
            f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}:{_TAG}",
            _COMMIT,
            transport=httpx.MockTransport(handle),
            provenance=_nothing_asked(),
        )

    assert refused.value.retryable is retryable


@pytest.mark.asyncio
async def test_an_unreachable_registry_refuses_the_deploy_for_now():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(ProvenanceRefused) as refused:
        await pin_sandbox_image(
            f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}:{_TAG}",
            _COMMIT,
            transport=httpx.MockTransport(refuse),
            provenance=_nothing_asked(),
        )

    assert refused.value.retryable


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reference",
    [
        "cloud-agent-sandbox:local",
        "localhost/cloud-agent-sandbox:local",
        DEFAULT_SANDBOX_IMAGE_REPOSITORY,
        f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}:{_TAG} ",
        f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@sha256:short",
    ],
)
async def test_a_reference_outside_a_reachable_registry_is_refused_unasked(reference):
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"asked {request.url}")

    with pytest.raises(ProvenanceRefused):
        await pin_sandbox_image(
            reference,
            _COMMIT,
            transport=httpx.MockTransport(unreachable),
            provenance=_nothing_asked(),
        )


# ---------------------------------------------------------- what a Host pulls


def _host_pull(tmp_path: Path, image: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the Host's pull of a published sandbox image, with only Docker stubbed."""
    source = _SANDBOX_HOST.read_text()
    start = source.index("pull_published_sandbox_image() {")
    function = source[start : source.index("\n}\n", start) + 3]
    calls = tmp_path / "docker-calls"
    harness = tmp_path / "pull.sh"
    harness.write_text(
        "set -euo pipefail\n"
        "log() { printf '%s\\n' \"$*\"; }\n"
        "die() { printf '%s\\n' \"$*\" >&2; exit 1; }\n"
        f"docker() {{ printf '%s\\n' \"$*\" >> {shlex.quote(str(calls))}; }}\n"
        + function
        + f"SANDBOX_IMAGE={shlex.quote(image)}\n"
        + "pull_published_sandbox_image\n"
    )
    result = subprocess.run(
        ["bash", str(harness)],
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=False,
    )
    return result, calls.read_text().splitlines() if calls.exists() else []


def test_a_host_pulls_the_digest_it_was_given(tmp_path):
    image = f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@{_DIGEST}"

    result, docker = _host_pull(tmp_path, image)

    assert result.returncode == 0, result.stderr
    assert docker == [f"pull {image}"]


@pytest.mark.parametrize(
    "image",
    [
        f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}:{_TAG}",
        f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@sha256:{'D' * 64}",
        f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@sha256:short",
        f"{DEFAULT_SANDBOX_IMAGE_REPOSITORY}@{_DIGEST} --all-tags",
        f"@{_DIGEST}",
        "",
    ],
)
def test_a_host_refuses_to_pull_a_sandbox_image_by_tag(tmp_path, image):
    """A tag was never proven, and this host cannot prove it: it pulls nothing."""
    result, docker = _host_pull(tmp_path, image)

    assert result.returncode != 0
    assert "pulls a sandbox image by digest" in result.stderr
    assert docker == []
