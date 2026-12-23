"""The agent API's surface, pinned: coverage, order, and the served contract."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute

from cloud_agent.api import routes
from cloud_agent.app import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_FILE = REPO_ROOT / "apps" / "backend" / "openapi.json"

#: The prefix every surface router carries, and this test's scope.
AGENT_PREFIX = "/v1/agent"

_METHODS = ("get", "post", "put", "patch", "delete")


@pytest.fixture(scope="module")
def served() -> dict[str, Any]:
    """The OpenAPI document the app serves, built once: every test here only reads it."""
    return create_app().openapi()


def _surface_routes() -> list[tuple[APIRouter, APIRoute]]:
    """Every route the surfaces declare, with the surface it came from."""
    found: list[tuple[APIRouter, APIRoute]] = []
    for surface in routes.SURFACE_ROUTERS:
        for route in surface.routes:
            assert isinstance(route, APIRoute), f"{surface.prefix} holds a {type(route).__name__}"
            found.append((surface, route))
    return found


def _registrations(surfaces: list[tuple[APIRouter, APIRoute]]) -> list[tuple[str, str]]:
    """Every ``(path, method)`` declared, **duplicates included**."""
    return [
        (route.path, method)
        for _surface, route in surfaces
        for method in route.methods
        if method != "HEAD"
    ]


def _duplicate_registrations(surfaces: list[tuple[APIRouter, APIRoute]]) -> list[str]:
    """The ``(path, method)`` pairs more than one surface router registers."""
    seen: set[tuple[str, str]] = set()
    duplicates: set[str] = set()
    for path, method in _registrations(surfaces):
        if (path, method) in seen:
            duplicates.add(f"{method} {path}")
        seen.add((path, method))
    return sorted(duplicates)


def _shadowing_pairs(surfaces: list[tuple[APIRouter, APIRoute]]) -> list[str]:
    """Routes of two *different* surfaces whose patterns can match one URL."""
    sample = lambda route: re.sub(r"\{[^}]+\}", "sample", route.path)  # noqa: E731
    overlapping: list[str] = []
    for left_surface, left in surfaces:
        for right_surface, right in surfaces:
            if left_surface is right_surface:
                continue
            if left.path_regex.match(sample(right)) or right.path_regex.match(sample(left)):
                overlapping.append(f"{left.path} [{left.endpoint.__name__}]")
                overlapping.append(f"{right.path} [{right.endpoint.__name__}]")
    return sorted(set(overlapping))


def _fake_surface(*paths: str) -> APIRouter:
    """A router shaped like a surface, for the negative cases below."""
    router = APIRouter(prefix=AGENT_PREFIX)
    for path in paths:
        router.add_api_route(path, lambda: None, methods=["GET"])
    return router


def _fake_surfaces(*routers: APIRouter) -> list[tuple[APIRouter, APIRoute]]:
    return [(router, route) for router in routers for route in router.routes]


def test_every_agent_route_comes_from_a_surface_router(served: dict[str, Any]) -> None:
    """What the app publishes under the agent prefix is what the surfaces declare."""
    routes_served = {
        (path, method.upper())
        for path, item in served["paths"].items()
        if path.startswith(AGENT_PREFIX)
        for method in item
        if method in _METHODS
    }
    declared = set(_registrations(_surface_routes()))

    # The app also mounts routers this tuple does not own — hosts, usage, the
    # MCP relay, the admin surfaces — so the surfaces are a subset of what is
    # served. That each of them still *is* served is what this asserts: a
    # router dropped from the tuple, or mounted under a doubled prefix, stops
    # being covered here (``/v1/agent/v1/agent/...`` is what that looked like).
    # That none of them was lost outright is the contract file's job below: the
    # document it pins is the whole published surface.
    assert declared <= routes_served, f"declared but not served: {sorted(declared - routes_served)}"


def test_no_surface_router_registers_a_route_twice() -> None:
    """Two surfaces claiming one method and path is a silent overwrite."""
    duplicates = _duplicate_registrations(_surface_routes())
    assert not duplicates, (
        "two surface routers register the same method and path, so the mount order "
        "in api/routes.py decides which handler answers:\n" + "\n".join(duplicates)
    )


def test_the_duplicate_check_sees_a_duplicate() -> None:
    """Negative case for the check above, which passes on the tree either way."""
    surfaces = _fake_surfaces(_fake_surface("/jobs"), _fake_surface("/jobs"))
    assert _duplicate_registrations(surfaces) == [f"GET {AGENT_PREFIX}/jobs"]


def test_no_two_surfaces_shadow_each_other() -> None:
    """No surface's pattern can match another surface's URL."""
    overlapping = _shadowing_pairs(_surface_routes())

    assert not overlapping, (
        "these patterns can match one URL, so the mount order in api/routes.py now "
        "decides which handler answers; prove the order is safe before adding one:\n"
        + "\n".join(overlapping)
    )


def test_the_shadow_check_sees_an_overlap_between_two_surfaces() -> None:
    """Negative case: two surfaces, same prefix, one pattern matching the other."""
    surfaces = _fake_surfaces(_fake_surface("/jobs/archived"), _fake_surface("/jobs/{job_id}"))

    assert _shadowing_pairs(surfaces), (
        "an overlap between two routers that share the /v1/agent prefix must not be "
        "skipped, which is what comparing prefixes did"
    )


def test_the_shadow_check_sees_same_path_with_different_methods() -> None:
    """Separate methods still make the 405 Allow header depend on mount order."""
    get_surface = _fake_surface("/jobs")
    post_surface = APIRouter(prefix=AGENT_PREFIX)
    post_surface.add_api_route("/jobs", lambda: None, methods=["POST"])
    surfaces = _fake_surfaces(get_surface, post_surface)

    assert not _duplicate_registrations(surfaces)
    assert _shadowing_pairs(surfaces), (
        "different methods at the same path are not duplicate registrations, "
        "but the first surface decides the Allow header for an unsupported method"
    )


def test_host_drain_contract_publishes_the_required_epoch_cas(served: dict[str, Any]) -> None:
    schemas = served["components"]["schemas"]
    host = schemas["AgentRunnerHost"]
    acquire = schemas["AcquireHostDrainFenceRequest"]

    assert "drain_fence_epoch" in host["required"]
    assert host["properties"]["drain_fence_epoch"]["format"] == "uuid"
    assert "expected_fence_epoch" in acquire["required"]
    assert acquire["properties"]["expected_fence_epoch"]["format"] == "uuid"


def test_the_archive_bucket_field_says_the_bucket_is_set_once(served: dict[str, Any]) -> None:
    """A client reading the field learns that a bucket change is refused, not lossy."""
    schema = served["components"]["schemas"]["SetSandboxArchiveSettingsRequest"]
    description = schema["properties"]["s3_uri"]["description"]

    assert "The bucket is set once" in description
    assert "(409, archive_bucket_locked)" in description


def test_the_served_openapi_is_the_committed_contract(served: dict[str, Any]) -> None:
    """A shape change is a deliberate edit to the contract file, not a drift."""
    committed = json.loads(CONTRACT_FILE.read_text())

    assert served == committed, (
        "the served OpenAPI no longer matches "
        f"{CONTRACT_FILE.relative_to(REPO_ROOT)}.\n"
        "If the change is intended, regenerate it with:\n"
        '    python -c "import json,pathlib;from cloud_agent.app import create_app;'
        f"pathlib.Path('{CONTRACT_FILE.relative_to(REPO_ROOT)}').write_text("
        "json.dumps(create_app().openapi(), sort_keys=True, indent=2, "
        'ensure_ascii=False) + \\"\\n\\")"\n'
        "then run `npm run generate:api-types` in apps/frontend for the web client's types,\n"
        "and say in the pull request what moved."
    )


def test_every_route_that_takes_an_idempotency_key_refuses_a_blank_one() -> None:
    """FastAPI drops the limits of a type declared with ``= Header(...)``, so each is asked."""
    taken = {
        route.path: header
        for included in create_app().routes
        if hasattr(included, "effective_route_contexts")
        for route in included.effective_route_contexts()
        if isinstance(route.original_route, APIRoute)
        for header in route.original_route.dependant.header_params
        if header.name == "idempotency_key"
    }

    assert len(taken) == 6
    for path, header in taken.items():
        kept, refused = header.validate(" key-1 ", {}, loc=("header",))
        assert (kept, not refused) == ("key-1", True), path
        for blank in ("", "   "):
            assert header.validate(blank, {}, loc=("header",))[1], path
