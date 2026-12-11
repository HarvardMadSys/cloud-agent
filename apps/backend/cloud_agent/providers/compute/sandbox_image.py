"""Find, and pin, the sandbox image the release pipeline published for one commit.

An automatically configured Host pulls this image instead of building one,
so the groups it creates record a registry digest that any other Host can
fetch: the precondition for restoring them elsewhere from a checkpoint. The
publish workflow tags every published sandbox image ``sandbox-<commit>`` and
attests its build provenance. A tag is only a name, which anyone who can write
to the package can point at other bytes, so a digest read from one is kept
only once :mod:`.sandbox_provenance` proves the publish workflow built it from
that commit, and a Host is handed the digest, never the tag.

Only anonymous registry access is attempted. :func:`find_published_sandbox_image`
answers ``None`` for a private or unreachable registry, a commit that was never
published, or an image nothing proves, and the Host builds its image as
before. :func:`pin_sandbox_image`, which names the image a Host deploys, refuses
instead.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Final

import httpx

from cloud_agent.providers.compute.sandbox_provenance import ProvenanceRefused, SandboxProvenance
from cloud_agent_shared.sandbox_restore import pullable_image

logger = logging.getLogger(__name__)

#: Where this repository's release pipeline publishes the sandbox image.
#: A distribution that publishes elsewhere sets its own; empty disables it.
DEFAULT_SANDBOX_IMAGE_REPOSITORY: Final = "ghcr.io/harvardmadsys/cloud-agent-sandbox"
_REPOSITORY: Final = r"([a-z0-9.-]+(?::[0-9]{1,5})?)/([a-z0-9]+(?:[._/-][a-z0-9]+)*)"
_REPOSITORY_RE: Final = re.compile(_REPOSITORY)
_REFERENCE_RE: Final = re.compile(
    rf"(?P<repository>{_REPOSITORY})"
    r"(?::(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}))?"
    r"(?:@(?P<digest>sha256:[0-9a-f]{64}))?"
)
_BEARER_RE: Final = re.compile(r'(\w+)="([^"]*)"')
_ACCEPT: Final = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)
#: One per process: a digest proven for one Host's deploy is not looked up
#: again for the next Host of the same release.
_PROVENANCE: Final = SandboxProvenance()


def sandbox_image_repository() -> str:
    """The configured repository, or ``""`` when automatic setups should build."""
    configured = os.environ.get("AGENT_COMPUTE_SANDBOX_IMAGE_REPOSITORY")
    return (DEFAULT_SANDBOX_IMAGE_REPOSITORY if configured is None else configured).strip()


async def _anonymous_token(client: httpx.AsyncClient, challenge: str) -> str:
    """The bearer token a registry's ``WWW-Authenticate`` challenge hands anyone."""
    fields = dict(_BEARER_RE.findall(challenge))
    realm = fields.pop("realm", "")
    if not realm.startswith("https://"):
        raise ProvenanceRefused("The registry asks for credentials somewhere other than HTTPS")
    try:
        token = await client.get(realm, params=fields)
    except httpx.InvalidURL:
        raise ProvenanceRefused("The registry asks for credentials at no valid address") from None
    if token.status_code != 200:
        raise ProvenanceRefused(
            f"The registry gave no anonymous token ({token.status_code})",
            retryable=token.status_code == 429 or token.status_code >= 500,
        )
    try:
        body = token.json()
    except ValueError:
        body = None
    # An answer that is not the documented object is refused, not retried:
    # asking again would get the same one.
    bearer = (body.get("token") or body.get("access_token")) if isinstance(body, dict) else None
    if not isinstance(bearer, str) or not bearer:
        raise ProvenanceRefused("The registry offers no anonymous access to the image")
    return bearer


async def _registry_digest(
    repository: str, tag: str, transport: httpx.AsyncBaseTransport | None
) -> str:
    """The digest ``<repository>:<tag>`` names right now, as the registry reports it."""
    matched = _REPOSITORY_RE.fullmatch(repository)
    if matched is None:
        raise ProvenanceRefused(f"{repository} is not a registry repository")
    registry, name = matched.groups()
    url = f"https://{registry}/v2/{name}/manifests/{tag}"
    try:
        async with httpx.AsyncClient(timeout=10.0, transport=transport) as client:
            response = await client.head(url, headers={"Accept": _ACCEPT})
            challenge = response.headers.get("www-authenticate", "")
            if response.status_code == 401 and challenge.lower().startswith("bearer "):
                bearer = await _anonymous_token(client, challenge)
                response = await client.head(
                    url, headers={"Accept": _ACCEPT, "Authorization": f"Bearer {bearer}"}
                )
    except httpx.HTTPError as exc:
        logger.warning(
            "published sandbox image lookup failed",
            extra={
                "event": "compute_sandbox_image_lookup_failed",
                "error_type": type(exc).__name__,
            },
        )
        raise ProvenanceRefused(
            f"The registry could not be asked for {repository}:{tag}", retryable=True
        ) from None
    digest = response.headers.get("docker-content-digest", "")
    if response.status_code != 200 or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ProvenanceRefused(
            f"The registry has no image {repository}:{tag} ({response.status_code})",
            retryable=response.status_code == 429 or response.status_code >= 500,
        )
    return digest


async def find_published_sandbox_image(
    commit: str,
    *,
    repository: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    provenance: SandboxProvenance | None = None,
) -> str | None:
    """Return ``<repository>@<digest>`` for ``sandbox-<commit>`` once proven, or ``None``.

    The digest pins exactly the image that was published; a later push to the
    tag cannot change what a Host created from this setup runs.
    """
    repository = sandbox_image_repository() if repository is None else repository
    if (
        not repository
        or _REPOSITORY_RE.fullmatch(repository) is None
        or not re.fullmatch(r"[0-9a-f]{40}", commit)
    ):
        return None
    try:
        digest = await _registry_digest(repository, f"sandbox-{commit}", transport)
        reference = f"{repository}@{digest}"
        if not pullable_image(reference):
            return None
        await (provenance or _PROVENANCE).verify(digest, commit)
    except ProvenanceRefused as exc:
        logger.info(
            "no proven published sandbox image",
            extra={"event": "compute_sandbox_image_unproven", "reason": str(exc)},
        )
        return None
    return reference


async def pin_sandbox_image(
    reference: str,
    commit: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    provenance: SandboxProvenance | None = None,
) -> str:
    """The ``<repository>@<digest>`` a Host pulls for ``reference`` while deploying ``commit``.

    ``reference`` is ``<repository>:<tag>``, as a deployment template writes
    it, or names its digest. A tag is resolved once, here; the digest is
    returned only when its provenance names ``commit``, so the Host runs the
    bytes this process proved, whatever the tag names by the time it pulls.
    Raises :class:`ProvenanceRefused` for anything else.
    """
    matched = _REFERENCE_RE.fullmatch(reference)
    # Checked before any request: a Host pulls only from a registry with a
    # hostname, as `pullable_image` defines one.
    if matched is None or not pullable_image(f"{matched['repository']}@sha256:{'0' * 64}"):
        raise ProvenanceRefused("The sandbox image is not an image in a registry Hosts can reach")
    repository, tag, digest = matched.group("repository", "tag", "digest")
    if digest is None:
        if tag is None:
            raise ProvenanceRefused("The sandbox image names neither a tag nor a digest")
        digest = await _registry_digest(repository, tag, transport)
    await (provenance or _PROVENANCE).verify(digest, commit)
    return f"{repository}@{digest}"


__all__ = [
    "DEFAULT_SANDBOX_IMAGE_REPOSITORY",
    "find_published_sandbox_image",
    "pin_sandbox_image",
    "sandbox_image_repository",
]
