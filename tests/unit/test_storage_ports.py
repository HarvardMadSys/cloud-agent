"""A repository's own methods are its contract, and the ports that repeat one only go.

Five properties, of the rule in ``docs/developer/code-structure.md``:

* the storage assembly annotates a capability with a port only where
  ``PORTS_TO_FOLD`` lists it, and names the repository class everywhere else;
* every Protocol in the storage port modules belongs to one of those, or is listed
  as having several implementations, so a new one that repeats a repository is
  refused;
* until it is folded, a port states every public method of its repository and
  nothing else, so its callers see the whole contract in one place;
* once it is folded, nothing above storage puts a Protocol of its own in the
  port's place: a route or a flow takes ``Storage``;
* no port imports ``cloud_agent.storage``, so the dependency keeps pointing
  inward.

Signature compatibility is checked by mypy: at the typed assignments in
``storage.assembly.Storage`` while a port exists, and at each call afterwards.
"""

from __future__ import annotations

import ast
from importlib import import_module
from pathlib import Path

import pytest
from tests.support.storage import ASSEMBLED

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTION = REPO_ROOT / "apps" / "backend" / "cloud_agent"
PORTS_DIR = PRODUCTION / "ports"
ASSEMBLY = PRODUCTION / "storage" / "assembly.py"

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

#: The packages that take ``Storage``. The ones below storage cannot import it,
#: and declare a small Protocol of what they need.
ABOVE_STORAGE = (
    "api",
    "application",
    "bootstrap",
    "deployment",
    "goals",
    "metrics",
    "workers",
)

#: Protocols that stood in for a port before ``Storage`` did. Remove an entry
#: with its Protocol; add none.
PROTOCOLS_TO_REMOVE = {("api/config.py", "model_preferences")}


def _assembled() -> dict[str, str | None]:
    """Each capability of ``Storage``, with the port that annotates it or ``None``."""
    found: dict[str, str | None] = {}
    for node in ast.walk(ast.parse(ASSEMBLY.read_text())):
        if isinstance(node, ast.AnnAssign):
            target, port = node.target, ast.unparse(node.annotation)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, port = node.targets[0], None
        else:
            continue
        if isinstance(target, ast.Attribute) and ast.unparse(target.value) == "self":
            found[target.attr] = port
    assert set(found) == set(ASSEMBLED), "the scan and the assembly disagree"
    return found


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


def test_a_port_that_repeats_a_repository_only_goes() -> None:
    """The assembly's port annotations are the listed ones, no more and no fewer."""
    annotated = {capability for capability, port in _assembled().items() if port is not None}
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
    named = {port for port in _assembled().values() if port is not None}
    assert not named & SEVERAL_IMPLEMENTATIONS
    in_use = {base.__name__ for port in named for base in protocols[port].__mro__}
    assert set(protocols) - in_use == SEVERAL_IMPLEMENTATIONS | PARTS_OF_LISTED_PORTS, (
        "a Protocol in ports/ needs several implementations; a caller below storage declares "
        "the few methods it needs in its own module"
    )


@pytest.mark.parametrize("capability", sorted(PORTS_TO_FOLD))
def test_a_port_states_its_whole_repository(capability: str) -> None:
    """Nothing is left out of a port, and the repository itself defines all it states."""
    port = _protocols()[str(_assembled()[capability])]
    repository = type(ASSEMBLED[capability])
    assert _public(repository) == _public(port)
    inherited = {name for name in _public(port) if getattr(repository, name) is getattr(port, name)}
    assert not inherited, f"{repository.__name__} does not implement {sorted(inherited)}"


def test_no_two_repositories_share_a_method_name() -> None:
    """One flat fake can stand for several capabilities (``tests/support/storage.py``).

    A name that two of them had would answer for both. The admin read models
    share names (``detail``) and have fakes of their own.
    """
    owners: dict[str, str] = {}
    for capability, repository in ASSEMBLED.items():
        if ".repositories.admin." in type(repository).__module__:
            continue
        for name in _public(type(repository)):
            assert name not in owners, f"{name}: both {owners[name]} and {capability}"
            owners[name] = capability


def _protocol_attributes(source: str) -> set[str]:
    """What the Protocols a module declares name as attributes or properties."""
    return {
        child.target.id if isinstance(child, ast.AnnAssign) else child.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ClassDef)
        and any(ast.unparse(base).split(".")[-1] == "Protocol" for base in node.bases)
        for child in node.body
        if (isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name))
        or (isinstance(child, ast.FunctionDef) and child.decorator_list)
    }


def test_callers_above_storage_take_the_assembly() -> None:
    """No route or flow declares a Protocol of a capability whose port is gone."""
    folded = {capability for capability, port in _assembled().items() if port is None}
    declared = {
        (path.relative_to(PRODUCTION).as_posix(), name)
        for package in ABOVE_STORAGE
        for path in sorted((PRODUCTION / package).rglob("*.py"))
        for name in _protocol_attributes(path.read_text()) & folded
    }
    added = sorted(declared - PROTOCOLS_TO_REMOVE)
    assert not added, (
        f"{added}: take Storage from cloud_agent.storage.assembly and call "
        "store.<capability>.<method>, as api/teams.py does"
    )
    gone = sorted(PROTOCOLS_TO_REMOVE - declared)
    assert not gone, f"{gone} are gone; remove them from PROTOCOLS_TO_REMOVE"


@pytest.mark.parametrize(
    "source",
    [
        "class _S(Protocol):\n    teams: TeamMethods",
        "class _S(Base, typing.Protocol):\n    teams: TeamMethods",
        "class _S(Protocol):\n    @property\n    def teams(self) -> TeamMethods: ...",
        "def flow():\n    class _S(Protocol):\n        teams: TeamMethods",
    ],
)
def test_the_protocol_scanner_sees_every_form(source: str) -> None:
    """Negative controls: a stand-in for ``Storage`` cannot hide behind syntax."""
    assert _protocol_attributes(source) == {"teams"}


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
