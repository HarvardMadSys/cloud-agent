"""Turn a source Compose file into the one a release deploys.

Compose interpolates the whole file before anything else, so a `build:` with a
required argument fails to parse on a deployment that has only images. This sets
each service's image from the release manifest and deletes its `build`; nothing
else changes (`test_artifact_compose.py`).

One service may build a role's image and others follow it, naming the same image
with `pull_policy: never`. A follower gets the manifest's image too, and loses
its `pull_policy`, because a release pulls.

Third-party images (Postgres, nginx, pgAdmin) are kept, and must be named by the
digest of their multi-architecture index with the version tag beside it. A tag
alone once changed a database's minor version in an unrelated deploy.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:  # pragma: no cover - annotations only, and they are strings
    from collections.abc import Mapping, Sequence

#: Which release role supplies each service, per stack: the runner image also
#: runs the sandbox manager and the archive relay, and the tunnel image every
#: tunnel.
STACKS: dict[str, dict[str, tuple[str, ...]]] = {
    "control-plane": {
        "control": (
            "keys",
            "migrate",
            "control-plane",
            "mcp-relay",
            "github-relay",
            "model-relay",
        ),
        "web": ("web",),
    },
    "host": {
        "runner": ("runner", "sandbox-manager", "archive-relay"),
        "tunnel": ("mcp-tunnel", "control-plane-tunnel", "github-tunnel", "model-tunnel"),
    },
}

#: The web variant the control-plane stack can serve.
WEB_VARIANTS = ("root",)

_IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]*@sha256:[0-9a-f]{64}$")

#: `name:version@sha256:<index digest>`, with an optional registry and port. The
#: tag must start with a dotted version, so a floating one is refused.
_PINNED_RE = re.compile(
    r"^[a-z0-9][a-z0-9._/:-]*:[0-9]+(?:\.[0-9]+)+[A-Za-z0-9._-]{0,100}@sha256:[0-9a-f]{64}$"
)


class ComposeError(Exception):
    """Raised when a stack cannot be rendered from this manifest."""


def is_pinned(reference: object) -> bool:
    """Whether a third-party image is named by version tag and digest together."""
    return isinstance(reference, str) and _PINNED_RE.fullmatch(reference) is not None


def image_placeholder(role: str) -> str:
    """The only unbound image reference permitted in a packaged recipe."""
    return f"${{AGENT_{role.upper()}_IMAGE:?release manifest must supply {role}}}"


def recipe_template(document: Mapping[str, Any], stack: str) -> dict[str, Any]:
    """Remove builds before archiving; bind the release's digests when deploying."""
    return render(
        document,
        stack,
        {role: image_placeholder(role) for role in STACKS[stack]},
        "root" if stack == "control-plane" else None,
    )


def images_from_manifest(manifest: Mapping[str, Any], variant: str | None = None) -> dict[str, str]:
    """The digest reference for each role this manifest carries.

    `variant` selects the web image; a host stack passes None and takes none.
    """
    if variant is not None and variant not in WEB_VARIANTS:
        raise ComposeError(f"unknown web variant {variant!r}; expected one of {WEB_VARIANTS}")

    images: dict[str, str] = {}
    for artifact in manifest.get("artifacts") or ():
        role = artifact.get("role")
        if role == "web" and artifact.get("variant") != variant:
            # Not the console this stack serves: a host stack serves none.
            continue
        reference = artifact.get("image", "")
        if not _IMAGE_RE.fullmatch(reference):
            raise ComposeError(
                f"artifact {role!r} is {reference!r}: a release deploys digests, and a "
                "recipe generated from a tag would deploy whatever that tag points at"
            )
        if role in images:
            raise ComposeError(f"artifact {role!r} appears twice in the manifest")
        images[role] = reference

    # `render` checks completeness, which depends on the stack.
    return images


def render(
    document: Mapping[str, Any], stack: str, images: Mapping[str, str], variant: str | None
) -> dict[str, Any]:
    """Set the images, drop the builds, and refuse anything else that moved."""
    if stack not in STACKS:
        raise ComposeError(f"unknown stack {stack!r}; this generator knows {sorted(STACKS)}")

    services = document.get("services")
    if not isinstance(services, dict) or not services:
        raise ComposeError("the source Compose file declares no services")

    rendered = yaml.safe_load(yaml.safe_dump(document, sort_keys=False))
    for role, names in STACKS[stack].items():
        if role == "web" and variant is None:
            raise ComposeError("the control-plane stack needs --variant root")
        if role not in images:
            raise ComposeError(
                f"the manifest carries no {role!r} artifact, and this stack runs "
                f"{list(names)} from it"
            )
        built = _built_images(services, role, names)
        for name in names:
            service = services[name]
            follows_builder = (
                "build" not in service
                and service.get("image") in built
                and service.get("pull_policy") == "never"
            )
            if (
                "build" not in service
                and not follows_builder
                and service.get("image") != image_placeholder(role)
            ):
                raise ComposeError(
                    f"service {name!r} has neither a source build, nor the image a {role!r} "
                    "service builds with `pull_policy: never`, nor the recipe's "
                    f"{role!r} image placeholder; the mapping and the stack have drifted apart"
                )
            rendered["services"][name]["image"] = images[role]
            rendered["services"][name].pop("build", None)
            if follows_builder:
                rendered["services"][name].pop("pull_policy", None)

    leftovers = sorted(
        name
        for name, service in rendered["services"].items()
        if isinstance(service, dict) and "build" in service
    )
    if leftovers:
        raise ComposeError(
            f"these services still carry `build`, so the release recipe would depend on "
            f"source: {leftovers}. Add them to STACKS under the role that supplies them."
        )

    unpinned = unpinned_third_party_images(rendered, stack)
    if unpinned:
        raise ComposeError(
            f"a third-party image must be named by its version tag and the digest of its "
            f"multi-architecture index, `name:tag@sha256:<digest>`; a tag alone deploys "
            f"whatever it points to on the day: {unpinned}"
        )
    return rendered


def unpinned_third_party_images(document: Mapping[str, Any], stack: str) -> list[str]:
    """Each service no release role supplies whose image is not pinned, and what it names."""
    owned = {name for names in STACKS[stack].values() for name in names}
    unpinned = []
    for name, service in sorted((document.get("services") or {}).items()):
        image = service.get("image") if isinstance(service, dict) else None
        if name not in owned and not is_pinned(image):
            unpinned.append(f"{name} runs {image!r}")
    return unpinned


def _built_images(services: Mapping[str, Any], role: str, names: Sequence[str]) -> set[str]:
    """The images this role's own source builds name, which its followers may run."""
    built: set[str] = set()
    for name in names:
        service = services.get(name)
        if service is None:
            raise ComposeError(
                f"service {name!r} is mapped to role {role!r} but the Compose file has "
                "no such service; the mapping and the stack have drifted apart"
            )
        if "build" in service and service.get("image"):
            built.add(service["image"])
    return built


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--compose", type=Path, required=True)
    parser.add_argument("--stack", required=True, choices=sorted(STACKS))
    parser.add_argument("--variant", choices=WEB_VARIANTS, default=None)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)

    try:
        manifest = json.loads(arguments.manifest.read_text())
        source = yaml.safe_load(arguments.compose.read_text())
        images = images_from_manifest(manifest, arguments.variant)
        rendered = render(source, arguments.stack, images, arguments.variant)
    except (ComposeError, yaml.YAMLError, json.JSONDecodeError) as error:
        print(f"refusing to write a release Compose file: {error}", file=sys.stderr)
        return 1

    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(yaml.safe_dump(rendered, sort_keys=False))
    print(
        f"wrote {arguments.output} for {arguments.stack}: "
        f"{len(rendered['services'])} services, no build left"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - the CLI is the entry point
    raise SystemExit(main())
