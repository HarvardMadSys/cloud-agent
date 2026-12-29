"""A repository's own methods are its contract, and the ports that repeat one only go.

Five properties, of the rule in ``docs/developer/code-structure.md``:

* the storage assembly annotates a capability with a port only where
  ``PORTS_TO_FOLD`` lists it, and names the repository class everywhere else;
* every Protocol in the storage port modules belongs to one of those, or is listed
  as having several implementations, so a new one that repeats a repository is
  refused;
* until it is folded, a port states every public method of its repository and
  nothing else, so its callers see the whole contract in one place;
* once it is folded, nothing above storage states the repository again in a
  Protocol of its own: a route or a flow takes ``Storage``;
* no port imports ``cloud_agent.storage``, so the dependency keeps pointing
  inward.

Signature compatibility is checked by mypy: at the typed assignments in
``storage.assembly.Storage`` while a port exists, and at each call afterwards.
"""

from __future__ import annotations

import ast
from importlib import import_module
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.support.import_boundaries import file_imports, matches_package
from tests.support.storage import ASSEMBLED, repository_class

from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION = REPO_ROOT / "apps" / "backend" / "cloud_agent"
PORTS_DIR = PRODUCTION / "ports"

#: The capabilities whose port repeats its repository. The list only gets
#: shorter. To fold one, move the port's docstrings onto the repository's methods
#: and its value types to ``domain/``, take ``Storage`` in the routes and flows
#: that named it, give each module below storage a small Protocol of its own, name
#: the class in the assembly, then delete the port and its name here. ``teams``
#: was the first.
PORTS_TO_FOLD = {
    "admin_account_impact",
    "admin_conversations",
    "admin_credentials",
    "admin_database",
    "admin_overview",
    "admin_runs",
    "admin_sandboxes",
    "admin_tokens",
    "admin_usage",
    "agent_memory",
    "attachments",
    "attempt_commands",
    "attempt_summaries",
    "audit",
    "audit_log",
    "command_executions",
    "compute_resources",
    "context_queries",
    "conversation_commands",
    "conversation_queries",
    "credential_queries",
    "environment_snapshots",
    "environments",
    "execution_queries",
    "file_activity_queries",
    "file_restores",
    "github_relay",
    "goal_wakeups",
    "goals",
    "host_capacity",
    "host_pool",
    "ledger",
    "local_accounts",
    "mcp",
    "mcp_catalog",
    "metrics",
    "model_connections",
    "operation_measurements",
    "operator_models",
    "owner_usage",
    "owner_work",
    "pending_messages",
    "profiling_control",
    "projects",
    "residency",
    "sandbox",
    "sandbox_incidents",
    "session_fork",
    "settings",
    "skills",
    "source_control",
    "ssh_servers",
    "subscription_logins",
    "subscription_models",
    "team_admin",
    "user_profile",
    "web_search",
}

#: Ports that stay, because storage is one of several implementations: the
#: other ``ChangeWakes`` is ``workers/change_wakes.py``. The adapters in
#: ``ports/external/`` implement no storage and are not read here.
SEVERAL_IMPLEMENTATIONS = {"ChangeWakes"}

#: Protocols that go with a listed port: what ``admin_sandboxes`` returns as its
#: ``inventory``, and the two parts of ``environments`` that a claim uses.
PARTS_OF_LISTED_PORTS = {"AdminSandboxInventory", "EnvironmentExecutionRepository"}

#: Packages above storage that the imports do not show to be: ``metrics`` does not
#: import it yet, and storage still imports ``goals.models``.
ALSO_ABOVE_STORAGE = {"goals", "metrics"}

#: Protocols that stood in for a port before ``Storage`` did. Remove an entry
#: with its Protocol; add none.
PROTOCOLS_TO_REMOVE = {("api/config.py", "ModelPreferenceReader")}

#: Shared vocabulary beside the ports, with no Protocol of its own.
NOT_PORTS = {"__init__.py", "errors.py"}


def _port_files() -> list[Path]:
    files = sorted(p for p in PORTS_DIR.glob("*.py") if p.name not in NOT_PORTS)
    assert files, f"no storage ports found under {PORTS_DIR}"
    return files


def _protocols() -> dict[str, type]:
    """Every Protocol a storage port module defines, by name."""
    found: dict[str, type] = {}
    for path in _port_files():
        module = import_module(f"cloud_agent.ports.{path.stem}")
        for name, value in vars(module).items():
            if (
                isinstance(value, type)
                and value.__module__ == module.__name__
                and getattr(value, "_is_protocol", False)
            ):
                assert name not in found, f"{name}: two port modules define it"
                found[name] = value
    return found


def _public(cls: type) -> set[str]:
    """Methods a caller can call; a property is an attribute, not a method."""
    return {name for name in dir(cls) if name[0] != "_" and callable(getattr(cls, name))}


def test_the_assembly_builds_what_its_source_says() -> None:
    """The capabilities these tests and the fakes read from the source are the built ones."""
    built = vars(Storage(cast("Any", None)))
    assert {name: type(repository) for name, repository in built.items()} == {
        name: repository_class(name) for name in ASSEMBLED
    }


def test_a_port_that_repeats_a_repository_only_goes() -> None:
    """The assembly's port annotations are the listed ones, no more and no fewer."""
    annotated = {capability for capability, (_, port) in ASSEMBLED.items() if port is not None}
    added = sorted(annotated - PORTS_TO_FOLD)
    assert not added, (
        f"{added}: name the repository class in the assembly without a port, and write the "
        "contract in the docstrings of the repository's methods"
    )
    folded = sorted(PORTS_TO_FOLD - annotated)
    assert not folded, f"{folded} have no port any more; remove them from PORTS_TO_FOLD"


def test_every_storage_protocol_belongs_to_a_listed_port() -> None:
    """A Protocol in ``ports/`` is a listed port, a part of one, or has several implementations."""
    protocols = _protocols()
    named = {port for _, port in ASSEMBLED.values() if port is not None}
    assert not named & SEVERAL_IMPLEMENTATIONS
    in_use = {base.__name__ for port in named for base in protocols[port].__mro__}
    assert set(protocols) - in_use == SEVERAL_IMPLEMENTATIONS | PARTS_OF_LISTED_PORTS, (
        "a Protocol in ports/ needs several implementations; a caller below storage declares "
        "the few methods it needs in its own module"
    )


@pytest.mark.parametrize("capability", sorted(PORTS_TO_FOLD))
def test_a_port_states_its_whole_repository(capability: str) -> None:
    """Nothing is left out of a port, and the repository itself defines all it states."""
    port = _protocols()[str(ASSEMBLED[capability].port)]
    repository = repository_class(capability)
    assert _public(repository) == _public(port)
    inherited = {name for name in _public(port) if getattr(repository, name) is getattr(port, name)}
    assert not inherited, f"{repository.__name__} does not implement {sorted(inherited)}"


def test_no_two_repositories_share_a_method_name() -> None:
    """One flat fake can stand for several capabilities (``tests/support/storage.py``).

    A name that two of them had would answer for both. The admin read models
    share names (``detail``) and have fakes of their own.
    """
    owners: dict[str, str] = {}
    for capability in ASSEMBLED:
        repository = repository_class(capability)
        if ".repositories.admin." in repository.__module__:
            continue
        for name in _public(repository):
            assert name not in owners, f"{name}: both {owners[name]} and {capability}"
            owners[name] = capability


def _above_storage() -> set[str]:
    """The packages that take ``Storage``: they import it, and it imports none of them.

    A package below storage cannot import it, and declares a small Protocol of what it needs.
    """
    imports: dict[str, set[str]] = {}
    for path in PRODUCTION.rglob("*.py"):
        package = path.relative_to(PRODUCTION).parts[0]
        for module in file_imports(path, root=PRODUCTION, package_name="cloud_agent"):
            if matches_package(module, "cloud_agent") and module != "cloud_agent":
                imports.setdefault(package, set()).add(module.split(".")[1])
    return {
        package
        for package, imported in imports.items()
        if "storage" in imported and package not in imports["storage"] | {"storage"}
    }


def _name(node: ast.expr) -> str:
    """The last name in a base, a decorator or an annotation, without its type parameters."""
    return ast.unparse(node).split("[")[0].split(".")[-1]


def _protocol_members(source: str) -> Iterator[tuple[str, list[ast.stmt]]]:
    """Each Protocol a module declares, with its members and those it inherits in that module."""
    members: dict[str, list[ast.stmt]] = {"Protocol": []}
    classes = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ClassDef)]
    for node in sorted(classes, key=lambda node: node.lineno):
        inherited = [members[name] for name in map(_name, node.bases) if name in members]
        if inherited:
            members[node.name] = [*node.body, *chain.from_iterable(inherited)]
            yield node.name, members[node.name]


def _stand_ins(source: str, folded: dict[str, type]) -> set[str]:
    """The Protocols in ``source`` that state a folded repository again.

    One does if its methods are all methods of one such repository, or if it has the capability as
    an attribute whose type is the repository's class or says nothing (``Any``). An attribute of
    another type only shares the name.
    """
    found = set()
    for protocol, members in _protocol_members(source):
        methods: set[str] = set()
        attributes: dict[str, ast.expr] = {}
        for member in members:
            if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name):
                attributes[member.target.id] = member.annotation
            elif isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                if any("property" in _name(decorator) for decorator in member.decorator_list):
                    attributes[member.name] = member.returns or ast.Name("Any")
                elif not member.name.startswith("_"):
                    methods.add(member.name)
        for capability, repository in folded.items():
            typed = attributes.get(capability)
            if (methods and methods <= _public(repository)) or (
                typed is not None
                and (_name(typed) == "Any" or repository.__name__ in ast.unparse(typed))
            ):
                found.add(protocol)
    return found


def test_callers_above_storage_take_the_assembly() -> None:
    """No route or flow declares a Protocol of a repository whose port is gone."""
    folded = {name: repository_class(name) for name, (_, port) in ASSEMBLED.items() if port is None}
    above = _above_storage() | ALSO_ABOVE_STORAGE
    declared = {
        (path.relative_to(PRODUCTION).as_posix(), name)
        for path in PRODUCTION.rglob("*.py")
        if path.relative_to(PRODUCTION).parts[0] in above
        for name in _stand_ins(path.read_text(encoding="utf-8"), folded)
    }
    added = sorted(declared - PROTOCOLS_TO_REMOVE)
    assert not added, (
        f"{added}: take Storage from cloud_agent.storage.assembly and call "
        "store.<capability>.<method>, as api/teams.py does"
    )
    gone = sorted(PROTOCOLS_TO_REMOVE - declared)
    assert not gone, f"{gone} are gone; remove them from PROTOCOLS_TO_REMOVE"


def test_the_packages_above_storage_are_found() -> None:
    """The ones that build it, serve requests from it, and run flows and loops over it."""
    above = _above_storage()
    for package in sorted(ALSO_ABOVE_STORAGE):
        assert (PRODUCTION / package).is_dir(), f"{package} is gone: remove it from the list"
        assert package not in above, f"the imports show {package} now: remove it from the list"
    assert {"api", "application", "bootstrap", "deployment", "workers"} <= above
    assert not above & {"accounts", "mcp", "skills", "storage"}


@pytest.mark.parametrize(
    ("source", "refused"),
    [
        ("class S(Protocol):\n    async def get_team(self): ...", {"S"}),
        (
            "class S(Protocol):\n    def get_team(self): ...\n    def list_members(self): ...",
            {"S"},
        ),
        ("class S(Protocol[T]):\n    def get_team(self): ...", {"S"}),
        ("class S[T](Base, typing.Protocol):\n    def get_team(self): ...", {"S"}),
        ("def flow():\n    class S(Protocol):\n        def get_team(self): ...", {"S"}),
        (
            "class R(Protocol):\n    def get_team(self): ...\n"
            "class S(R, Protocol):\n    limit: int",
            {"R", "S"},
        ),
        ("class R(Protocol):\n    limit: int\nclass S(R):\n    teams: Any", {"S"}),
        ("class S(Protocol):\n    teams: Any", {"S"}),
        ("class S(Protocol):\n    teams: teams.PostgresTeamRepository | None", {"S"}),
        ("class S(Protocol):\n    @property\n    def teams(self) -> typing.Any: ...", {"S"}),
        ("class S(Protocol):\n    @property\n    def teams(self): ...", {"S"}),
        ("class S(Protocol):\n    teams: Sequence[str]", set()),
        ("class S(Protocol):\n    teams: dict[str, Any]", set()),
        ("class S(Protocol):\n    def cancel(self): ...", set()),
        ("class S(Protocol):\n    def get_team(self): ...\n    def cancel(self): ...", set()),
        (
            "class R(Protocol):\n    def cancel(self): ...\n"
            "class S(R, Protocol):\n    def get_team(self): ...",
            set(),
        ),
        ("class S(Base):\n    def get_team(self): ...", set()),
    ],
)
def test_a_protocol_that_states_a_repository_again_is_refused(
    source: str, refused: set[str]
) -> None:
    """Negative controls, and Protocols that only share a name with a capability."""
    assert _stand_ins(source, {"teams": repository_class("teams")}) == refused


def test_a_port_never_imports_storage() -> None:
    """The dependency points inward; a port that imports storage reverses it."""
    offenders = []
    for path in _port_files():
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            offenders += [
                f"{path.name}: {m}" for m in modules if m.startswith("cloud_agent.storage")
            ]
    assert not offenders, f"ports import storage: {offenders}"
