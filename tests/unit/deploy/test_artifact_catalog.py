"""The artifact catalog's projections and explicit compatibility boundary."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from deploy.release import artifact_catalog as catalog, generate_artifact_contracts as generate

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_catalog_pins_the_existing_five_release_cells() -> None:
    """Independent release expectations stay visible beside the shared data."""
    entries = catalog.artifacts()
    assert [entry.name for entry in entries] == [
        "control",
        "web-root",
        "runner",
        "sandbox",
        "tunnel",
    ]
    assert catalog.site_variants() == {
        "root": ("", "/api"),
    }
    assert {entry.name: entry.platform for entry in entries} == {
        "control": "linux/arm64",
        "web-root": "linux/arm64",
        "runner": "linux/amd64",
        "sandbox": "linux/amd64",
        "tunnel": "linux/amd64",
    }
    assert {entry.name: entry.publish_runner_labels for entry in entries} == {
        "control": ("ubuntu-24.04-arm",),
        "web-root": ("ubuntu-24.04-arm",),
        "runner": ("ubuntu-24.04",),
        "sandbox": ("ubuntu-24.04",),
        "tunnel": ("ubuntu-24.04",),
    }
    for entry in entries:
        assert (REPO_ROOT / entry.dockerfile).is_file(), entry.name


@pytest.mark.parametrize(
    ("name", "labels"),
    [
        ("sandbox", ["self-hosted", "Linux", "X64", "chameleon"]),
        # A pool's own label routes to its runners without `self-hosted`.
        ("sandbox", ["chameleon"]),
        ("sandbox", ["ubuntu-24.04", "chameleon"]),
        ("control", ["self-hosted", "Linux", "ARM64", "image-verify-arm64"]),
        # A hosted VM of the other architecture would build a foreign image.
        ("sandbox", ["ubuntu-24.04-arm"]),
        ("control", ["ubuntu-24.04"]),
        ("sandbox", []),
        ("sandbox", "ubuntu-24.04"),
        ("sandbox", None),
    ],
)
def test_a_cell_is_published_only_from_a_hosted_vm_of_its_architecture(
    tmp_path: Path, name: str, labels: list[str] | str | None
) -> None:
    """The generator copies these labels into publish.yml's matrix.

    A publishing cell holds the registry token and the OIDC token that signs
    the sandbox's provenance. Routed to a self-hosted pool, it would run on a
    machine other repositories' jobs share and that outlives every job.
    """
    document = catalog.read_document()
    (cell,) = [item for item in document["artifacts"] if item["name"] == name]
    if labels is None:
        del cell["publish_runner_labels"]
    else:
        cell["publish_runner_labels"] = labels
    changed = tmp_path / "artifact_catalog.json"
    changed.write_text(json.dumps(document))

    with pytest.raises(catalog.CatalogError, match="GitHub-hosted Ubuntu runner"):
        catalog.load_catalog(changed)


def test_manifest_visible_shape_requires_an_explicit_contract_decision(tmp_path: Path) -> None:
    document = catalog.read_document()
    document["artifacts"][0]["role"] = "renamed-control"
    changed = tmp_path / "artifact_catalog.json"
    changed.write_text(json.dumps(document))

    with pytest.raises(catalog.CatalogError, match="manifest-contract decision"):
        catalog.load_catalog(changed)


def test_generated_schema_and_publish_matrix_are_current() -> None:
    assert generate.stale_outputs() == []


def test_schema_version_is_not_rewritten_as_a_catalog_side_effect() -> None:
    schema = json.loads(generate.SCHEMA_PATH.read_text())
    schema["properties"]["schema_version"]["const"] = 2
    with pytest.raises(generate.GenerationError, match="compatibility decision"):
        generate.normalized_schema(schema)


def test_generated_schema_requires_every_catalog_cell_once() -> None:
    schema = generate.normalized_schema(json.loads(generate.SCHEMA_PATH.read_text()))
    artifacts = schema["properties"]["artifacts"]
    assert artifacts["minItems"] == artifacts["maxItems"] == len(catalog.artifacts())
    assert all(rule["minContains"] == rule["maxContains"] == 1 for rule in artifacts["allOf"])
    required = {
        (
            rule["contains"]["properties"]["role"]["const"],
            rule["contains"]["properties"].get("variant", {}).get("const"),
        )
        for rule in artifacts["allOf"]
    }
    assert required == {(entry.role, entry.variant) for entry in catalog.artifacts()}
    # Only the web variants the catalog builds: no published manifest carries another.
    web = [entry for entry in catalog.artifacts() if entry.role == "web"]
    properties = schema["$defs"]["artifact"]["properties"]
    assert properties["variant"]["enum"] == [entry.variant for entry in web]
    assert properties["base_path"]["enum"] == [entry.base_path for entry in web]
