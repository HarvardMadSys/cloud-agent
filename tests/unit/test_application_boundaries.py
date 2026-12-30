"""Keep HTTP adapters, domain vocabulary, and persistence ports directional."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from scripts import render_layers
from tests.support.import_boundaries import file_imports, imported_modules, matches_package

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "apps/backend"
CONTROL = BACKEND / "cloud_agent"
BACKEND_PACKAGES = (CONTROL, BACKEND / "cloud_agent_host", BACKEND / "cloud_agent_shared")


def test_backend_imports_use_installed_package_names() -> None:
    """Checkout-only namespace imports cannot bypass service boundaries.

    The host image flattens the Python packages rather than shipping
    ``apps/backend``. An import that names that checkout namespace can resolve
    in tests while failing in the deployed image, and the installed-package
    boundary checks would not recognize its implementation dependency.
    """
    offenders = []
    for package_root in BACKEND_PACKAGES:
        paths = sorted(package_root.rglob("*.py"))
        assert paths, f"no production sources found under {package_root}"
        for path in paths:
            targets = file_imports(path, root=package_root, package_name=package_root.name)
            forbidden = sorted(
                target for target in targets if matches_package(target, "apps.backend")
            )
            if forbidden:
                offenders.append(f"{path.relative_to(BACKEND)}: {forbidden}")
    assert not offenders, f"backend imports use the checkout namespace: {offenders}"


def _importers_of(package: str, *, but: set[str]) -> list[str]:
    """The modules of the control plane that import ``package``, outside the folders ``but`` names."""
    found = []
    for path in CONTROL.rglob("*.py"):
        relative = path.relative_to(CONTROL)
        if relative.parts[0] in but:
            continue
        targets = file_imports(path, root=CONTROL, package_name="cloud_agent")
        taken = sorted(target for target in targets if matches_package(target, package))
        if taken:
            found.append(f"{relative}: {taken}")
    return found


def test_only_api_and_app_assembly_import_http_adapters() -> None:
    """Background tasks and service startup must not depend on route modules.

    The relays are routes too, and may use what the API answers with.
    """
    offenders = _importers_of("cloud_agent.api", but={"api", "relays", "app.py"})
    assert not offenders, f"HTTP adapters imported below the API layer: {offenders}"


def test_only_the_app_assembly_imports_a_relay() -> None:
    """The API's routes take nothing from a relay either: what both need belongs below them."""
    offenders = _importers_of("cloud_agent.relays", but={"relays", "app.py"})
    assert not offenders, f"relays imported by something other than the listeners: {offenders}"


WEB_FRAMEWORKS = ("fastapi", "starlette")
#: What each inner layer must not import: rules and capability contracts stay
#: independent of their adapters, and no flow or rule names a web framework.
LAYER_FORBIDDEN_IMPORTS = {
    "domain": ("cloud_agent.storage", "cloud_agent.api", *WEB_FRAMEWORKS),
    "ports": ("cloud_agent.storage", "cloud_agent.api", *WEB_FRAMEWORKS),
    "application": WEB_FRAMEWORKS,
}


@pytest.mark.parametrize("layer", list(LAYER_FORBIDDEN_IMPORTS))
def test_inner_layers_do_not_import_adapters_or_web_frameworks(layer: str) -> None:
    """Flows and rules refuse with domain errors; only the API maps them onto HTTP.

    A flow also runs with no request behind it (a waiting message, a goal round,
    the recovery sweep), where an ``HTTPException`` is nobody's answer and its
    status code is a guess at what the caller should do.
    """
    offenders = []
    for path in (CONTROL / layer).rglob("*.py"):
        targets = file_imports(path, root=CONTROL, package_name="cloud_agent")
        forbidden = sorted(
            target
            for target in targets
            if any(matches_package(target, package) for package in LAYER_FORBIDDEN_IMPORTS[layer])
        )
        if forbidden:
            offenders.append(f"{path.relative_to(CONTROL)}: {forbidden}")
    assert not offenders, f"{layer} imports an adapter or a web framework: {offenders}"


def test_no_module_below_the_routes_raises_an_http_answer() -> None:
    """They refuse with ``Refused`` and ``Unavailable``, whose status ``api/errors.py`` decides."""
    layers = tomllib.loads(render_layers.LAYERS.read_text(encoding="utf-8"))["control_plane"][
        "layers"
    ]
    names = [layer["name"] for layer in layers]
    below = [name for layer in layers[names.index("routes") + 1 :] for name in layer["modules"]]
    paths = []
    for name in below:
        module = CONTROL.joinpath(*name.split("."))
        paths += module.rglob("*.py") if module.is_dir() else [module.with_suffix(".py")]
    offenders = []
    for path in paths:
        targets = file_imports(path, root=CONTROL, package_name="cloud_agent")
        forbidden = sorted(
            target
            for target in targets
            if matches_package(target, "fastapi") or matches_package(target, "starlette.exceptions")
        )
        if forbidden:
            offenders.append(f"{path.relative_to(CONTROL)}: {forbidden}")
    assert not offenders, f"raise a domain error in place of an HTTPException: {offenders}"


#: How many modules sit directly in ``cloud_agent/``, ``__init__`` aside. The top
#: level keeps the listeners (``app``), settings (``settings``,
#: ``setting_definition``), ``logging_utils`` and ``tokens``; every other module
#: belongs to a layer or a feature package. ``task_titles`` is the one still
#: flat: its only caller is a repository and it reads a setting at call time.
#: The set only shrinks: remove a name when its module leaves the top level.
#: Compared as names, so swapping one flat module for another is caught too.
TOP_LEVEL_MODULES = frozenset(
    {"app", "logging_utils", "setting_definition", "settings", "task_titles", "tokens"}
)


def test_the_top_level_only_shrinks() -> None:
    """A new control-plane module goes into a layer or a feature package."""
    modules = {path.stem for path in CONTROL.glob("*.py") if path.name != "__init__.py"}
    added = sorted(modules - TOP_LEVEL_MODULES)
    assert not added, f"new modules directly in cloud_agent/: {added}; put them in a layer"
    gone = sorted(TOP_LEVEL_MODULES - modules)
    assert not gone, f"{gone} left the top level; remove them from TOP_LEVEL_MODULES"


#: What a port may name besides the standard library and third-party packages:
#: vocabulary, wire models, shared contracts and other ports.
PORT_DEPENDENCIES = (
    "cloud_agent.domain",
    "cloud_agent.schemas",
    "cloud_agent.ports",
    "cloud_agent_shared",
)
#: First-party packages, of which a port may import only the ones above.
FIRST_PARTY = ("cloud_agent", "cloud_agent_host", "cloud_agent_shared")

#: Ports that still name a type outside the packages above, and why it has not
#: moved yet. Each is ``(port module, imported module)``; an entry is removed
#: when its type moves, and a stale one fails the test below.
PORT_IMPORT_EXCEPTIONS = {
    # Each of the following names part of a response-model tree whose siblings
    # live in the same module; moving the one a port names would split the
    # tree. The code-structure plan moves these modules' models to schemas/
    # whole, one pull request per module.
    ("ports/context_queries.py", "cloud_agent.context.context_dna"),
    ("ports/context_queries.py", "cloud_agent.context.context_insights"),
    ("ports/context_queries.py", "cloud_agent.context.context_request"),
    ("ports/file_activity.py", "cloud_agent.file_activity.models"),
}


def _port_imports() -> dict[str, set[str]]:
    """Every port module's first-party imports, keyed by its path under ``cloud_agent``."""
    found = {}
    for path in sorted((CONTROL / "ports").rglob("*.py")):
        targets = file_imports(path, root=CONTROL, package_name="cloud_agent")
        found[path.relative_to(CONTROL).as_posix()] = {
            target
            for target in targets
            if any(matches_package(target, package) for package in FIRST_PARTY)
        }
    assert found, "no port modules found"
    return found


def _excepted(port: str, target: str) -> bool:
    return any(
        port == excepted and matches_package(target, module)
        for excepted, module in PORT_IMPORT_EXCEPTIONS
    )


def test_ports_import_only_vocabulary_schemas_and_shared_contracts() -> None:
    """A port names the values it trades in; it does not depend on a feature's code.

    A port is what a caller and an implementation both import. Whatever it
    names, both of them depend on, so a port that imports a feature module makes
    every repository behind it depend on that feature as well.
    """
    offenders = []
    for port, targets in _port_imports().items():
        forbidden = sorted(
            target
            for target in targets
            if not any(matches_package(target, allowed) for allowed in PORT_DEPENDENCIES)
            and not _excepted(port, target)
        )
        if forbidden:
            offenders.append(f"{port}: {forbidden}")
    assert not offenders, f"a port imports outside domain/, schemas/ and shared: {offenders}"


def test_every_port_import_exception_is_still_needed() -> None:
    """An exception whose import is gone is removed, so the list only shrinks."""
    imports = _port_imports()
    stale = sorted(
        (port, module)
        for port, module in PORT_IMPORT_EXCEPTIONS
        if not any(matches_package(target, module) for target in imports.get(port, ()))
    )
    assert not stale, f"port import exceptions no longer needed: {stale}"


def test_port_import_scanner_refuses_feature_modules() -> None:
    """Negative controls: type-only, relative and deferred imports are all seen."""
    sources = [
        "from cloud_agent.skills.models import SkillLimits",
        "if TYPE_CHECKING:\n    from cloud_agent.memory.agent_memory import MemoryTask",
        "from ..usage import owner_usage",
        "import cloud_agent_host.runner",
        "def deferred():\n    from ..storage import assembly",
    ]
    for source in sources:
        assert any(
            any(matches_package(target, package) for package in FIRST_PARTY)
            and not any(matches_package(target, allowed) for allowed in PORT_DEPENDENCIES)
            for target in imported_modules(source, package="cloud_agent.ports")
        ), source


def test_import_scanner_catches_every_import_form() -> None:
    """Relative, deferred, type-only and namespace imports cannot bypass a boundary."""
    api = [
        "import cloud_agent.api.turns as turns",
        "from cloud_agent.api import turns",
        "from cloud_agent import api",
        "from ..api import turns",
        "from .. import api",
        "if TYPE_CHECKING:\n    from cloud_agent.api.turns import router",
        "def deferred():\n    from ..api import turns",
    ]
    checkout = [
        "from apps.backend import cloud_agent_shared",
        "from apps import backend",
        "from apps.backend import *",
    ]
    for package, sources in (("cloud_agent.api", api), ("apps.backend", checkout)):
        for source in sources:
            targets = imported_modules(source, package="cloud_agent.application")
            assert any(matches_package(target, package) for target in targets), source
