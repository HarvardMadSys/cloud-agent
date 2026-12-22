"""The comparison a control-plane acceptance makes, without a Docker daemon.

Whether what is running is what the release manifest named, as pure functions;
`acceptance.py` does the deploying. A container's image ID is a local config
digest, so the comparison uses `RepoDigests`, the registry's identity, and
refuses a container that has none (a locally built image). The registry does not
know what an artifact is for, so roles are read from the image's labels.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - annotations only, and they are strings
    from collections.abc import Mapping
    from pathlib import Path


#: Which Compose service runs which manifest role.
SERVICES = {"control-plane": "control", "mcp-relay": "control", "web": "web"}

#: The repository may carry a registry port, as `localhost:5000/…` does.
_DIGEST_RE = re.compile(r"^[a-z0-9][a-z0-9._:/-]*@(sha256:[0-9a-f]{64})$")


class AcceptanceError(Exception):
    """Raised when what is running is not what the release named."""


def registry_digest(reference: str) -> str:
    """The `sha256:…` a container must carry to be this artifact."""
    match = _DIGEST_RE.match(reference or "")
    if not match:
        raise AcceptanceError(f"{reference!r} is not an image digest reference")
    return match.group(1)


def expected_services(manifest: Mapping[str, Any], variant: str) -> dict[str, dict[str, str]]:
    """What each control-plane service must be running, from the manifest alone."""
    by_role: dict[str, dict[str, Any]] = {}
    for artifact in manifest.get("artifacts") or ():
        role = artifact.get("role")
        if role == "web" and artifact.get("variant") != variant:
            continue
        if role in by_role:
            raise AcceptanceError(f"the manifest carries two {role!r} artifacts")
        by_role[role] = artifact

    expected: dict[str, dict[str, str]] = {}
    for service, role in SERVICES.items():
        artifact = by_role.get(role)
        if artifact is None:
            raise AcceptanceError(f"the manifest carries no {role!r} artifact for this stack")
        expected[service] = {
            "digest": registry_digest(str(artifact.get("image", ""))),
            "revision": str(manifest.get("source_commit", "")),
            "role": role,
        }
        if role == "web":
            expected[service]["base_path"] = str(artifact.get("base_path", ""))
    return expected


def check_service(
    service: str, expected: Mapping[str, str], observed: Mapping[str, Any]
) -> list[str]:
    """Compare one running container with what the manifest asked for."""
    problems: list[str] = []

    digests = observed.get("repo_digests") or []
    if not digests:
        problems.append(
            f"{service} has no RepoDigests, so it was built here rather than pulled — the "
            "release names a registry digest and nothing local can stand in for it"
        )
    elif not any(str(entry).endswith("@" + expected["digest"]) for entry in digests):
        problems.append(f"{service} is running {sorted(digests)}, not {expected['digest']}")

    labels = observed.get("labels") or {}
    if labels.get("org.opencontainers.image.revision") != expected["revision"]:
        problems.append(
            f"{service} names revision {labels.get('org.opencontainers.image.revision')!r}, "
            f"and the release is {expected['revision']!r}"
        )
    if labels.get("io.hybridinference.artifact.role") != expected["role"]:
        problems.append(
            f"{service} declares role {labels.get('io.hybridinference.artifact.role')!r}, "
            f"expected {expected['role']!r}"
        )
    if (
        "base_path" in expected
        and labels.get("io.hybridinference.artifact.base_path") != expected["base_path"]
    ):
        problems.append(
            f"{service} declares base path "
            f"{labels.get('io.hybridinference.artifact.base_path')!r}, expected "
            f"{expected['base_path']!r}"
        )

    if problems:
        raise AcceptanceError("; ".join(problems))
    return [
        f"{service} runs {expected['digest'][:19]}… at revision {expected['revision'][:12]} "
        f"as role {expected['role']}"
    ]


def check_running(
    expected: Mapping[str, Mapping[str, str]], observed: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """Every expected service, and no service left unaccounted for."""
    missing = sorted(set(expected) - set(observed))
    if missing:
        raise AcceptanceError(f"the deployment is not running these services: {missing}")

    evidence: list[str] = []
    for service, want in sorted(expected.items()):
        evidence += check_service(service, want, observed[service])
    return evidence


def source_free(root: Path) -> None:
    """Refuse to call a directory a recipe root if it carries the source it replaces."""
    for name in (".git", "apps", "deploy/local"):
        if (root / name).exists():
            raise AcceptanceError(
                f"{root} contains {name}, so a deployment that works there says nothing about "
                "a deployment that has a recipe"
            )
