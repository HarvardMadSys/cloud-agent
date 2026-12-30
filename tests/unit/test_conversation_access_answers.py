"""The one answer to whether a chat may go on: allowed, denied with a reason, or unknown."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.storage import capability_mock, partial_storage

import cloud_agent
from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.application import conversation_access
from cloud_agent.application.conversation_access import (
    AGENT_ACCESS_WITHDRAWN,
    AgentAccessUnavailable,
    Allowed,
    Denied,
    Unknown,
    account_access,
    chat_repository_access,
    closed_repositories,
    environment_access,
    require_allowed,
)
from cloud_agent.domain.errors import Refused
from cloud_agent.environments.environments import EnvironmentAccessRevoked, EnvironmentNotFound
from cloud_agent.source_control.entitlement import (
    GitHubReconnectRequired,
    RepoAccessUnavailable,
    RepoNotAllowed,
    RepoRenamed,
)

_LOST = RepoNotAllowed("lost")
_SILENT = RepoAccessUnavailable("silent")


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> dict[str, Exception]:
    """What the check says of a repository, by name; it passes the others."""
    says: dict[str, Exception] = {}

    async def check(repo: str, user_id: str, **_asked: Any) -> None:
        assert user_id == "owner"
        if repo in says:
            raise says[repo]

    monkeypatch.setattr(conversation_access, "require_entitled_repo", check)
    return says


def _chat(*repos: str) -> dict[str, Any]:
    if len(repos) == 1:
        return {"repo": repos[0]}
    return {
        "repo": None,
        "thread_repositories": [{"repo": repo} for repo in repos],
        "project_name": "Shop" if repos else None,
    }


async def _ask(chat: dict[str, Any]) -> Any:
    store = partial_storage(source_control=None)
    return await chat_repository_access(chat, "owner", store=store, app_credentials=None)


def _owners(**answer: Any) -> SimpleNamespace:
    return SimpleNamespace(agent_access=AsyncMock(**answer))


@pytest.mark.parametrize("granted", [True, False])
async def test_an_account_is_allowed_or_denied_as_its_permissions_say(granted: bool) -> None:
    owners = _owners(return_value=SimpleNamespace(permits=lambda name: granted))

    access = await account_access(owners, "owner")

    if granted:
        assert access == Allowed()
        return
    assert isinstance(access, Denied)
    assert (access.reason.type, access.reason.message) == (
        "agent_access_denied",
        AGENT_ACCESS_WITHDRAWN,
    )


async def test_an_account_that_cannot_be_read_is_unknown() -> None:
    failure = OwnerDirectoryError("account store unavailable")

    silent = await account_access(_owners(side_effect=failure), "owner")

    assert isinstance(silent, Unknown) and isinstance(silent.reason, AgentAccessUnavailable)
    # The log shows what the directory met.
    assert silent.reason.__cause__ is failure
    assert isinstance(await account_access(None, "owner"), Unknown)


@pytest.mark.parametrize(
    ("chat", "says", "answer"),
    [
        (_chat(), {}, Allowed()),
        (_chat("a/one"), {}, Allowed()),
        (_chat("a/one"), {"a/one": _LOST}, Denied(_LOST)),
        (_chat("a/one"), {"a/one": _SILENT}, Unknown(_SILENT)),
        (_chat("a/one", "a/two"), {}, Allowed()),
        (_chat("a/one", "a/two"), {"a/two": _SILENT}, Unknown(_SILENT)),
    ],
)
async def test_every_repository_of_a_chat_has_to_pass(
    github: dict[str, Exception], chat: dict[str, Any], says: dict[str, Exception], answer: Any
) -> None:
    github.update(says)

    assert await _ask(chat) == answer


async def test_a_denied_repository_is_told_before_an_unknown_one(
    github: dict[str, Exception],
) -> None:
    github.update({"a/one": _SILENT, "a/two": _LOST})

    access = await _ask(_chat("a/one", "a/two"))

    assert isinstance(access, Denied)
    assert str(access.reason).startswith("lost To go on without it, remove it from the project")


@pytest.mark.parametrize(
    "reason", [RepoRenamed("a/one", "a/new"), GitHubReconnectRequired("again")]
)
async def test_a_reason_keeps_its_type_for_the_places_that_tell_it_apart(
    github: dict[str, Exception], reason: Exception
) -> None:
    github["a/one"] = reason

    assert await _ask(_chat("a/one")) == Denied(reason)


async def test_the_closed_repositories_are_named_each_with_its_own_answer(
    github: dict[str, Exception],
) -> None:
    github.update({"a/one": _SILENT, "a/two": _LOST})

    closed = await closed_repositories(
        ["a/one", "a/two", "a/three"],
        "owner",
        store=partial_storage(source_control=None),
        app_credentials=None,
    )

    assert closed == {"a/one": Unknown(_SILENT), "a/two": Denied(_LOST)}


@pytest.mark.parametrize(
    ("raised", "answer"),
    [
        (None, Allowed),
        (EnvironmentAccessRevoked("left the team"), Denied),
        (EnvironmentNotFound("Binding not found"), Denied),
        (ConnectionError("no answer"), Unknown),
    ],
)
async def test_an_environment_is_denied_only_when_the_database_says_so(
    raised: Exception | None, answer: type
) -> None:
    environments = capability_mock("environments")
    environments.require_binding_access.side_effect = raised

    access = await environment_access(partial_storage(environments=environments), "owner", "bound")

    assert type(access) is answer
    if raised is not None:
        assert access.reason is raised


@pytest.mark.parametrize("access", [Denied(Refused("forbidden", "no", "No.")), Unknown(_SILENT)])
def test_nothing_goes_on_without_a_clear_yes(access: Any) -> None:
    require_allowed(Allowed())
    with pytest.raises(type(access.reason)) as raised:
        require_allowed(access)
    assert raised.value is access.reason


#: The asks whose answer may allow a chat to go on. ``closed_repositories`` names all that is not
#: allowed instead.
_ASKS = {
    account_access.__name__,
    chat_repository_access.__name__,
    conversation_access.repository_access.__name__,
    environment_access.__name__,
}


def _asks_and_unrequired(source: str) -> tuple[set[str], list[int]]:
    """Which asks a module names, and the lines of those whose answer is not required to allow.

    Two forms are right: ``require_allowed(await ask(...))``, and ``access = await ask(...)`` with a
    ``require_allowed(access)`` further down in the same block. Any other mention is not, such as
    one that hands the ask on, whatever name it was imported under.
    """
    tree = ast.parse(source)
    names = {
        alias.asname or alias.name: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }

    def called(node: ast.AST | None) -> str | None:
        if isinstance(node, ast.Name):
            return names.get(node.id)
        return node.attr if isinstance(node, ast.Attribute) else None

    def asked(node: ast.AST | None) -> ast.AST | None:
        """What names the ask in ``await ask(...)``."""
        if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
            return node.value.func if called(node.value.func) in _ASKS else None
        return None

    def required(node: ast.AST) -> ast.expr | None:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            if called(call.func) == require_allowed.__name__ and len(call.args) == 1:
                return call.args[0]
        return None

    right: set[ast.AST | None] = set()
    for block in (
        value
        for node in ast.walk(tree)
        for _, value in ast.iter_fields(node)
        if isinstance(value, list)
    ):
        for at, statement in enumerate(block):
            right.add(asked(required(statement)))
            if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
                continue
            answer = ast.unparse(statement.targets[0])
            for later in block[at + 1 :]:
                if isinstance(later, ast.Assign) and answer in map(ast.unparse, later.targets):
                    break  # The name has another answer from here on.
                if (given := required(later)) is not None and ast.unparse(given) == answer:
                    right.add(asked(statement.value))
    mentions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Name | ast.Attribute) and called(node) in _ASKS
    ]
    unrequired = [node.lineno for node in mentions if node not in right]
    return {str(called(node)) for node in mentions}, unrequired


_FROM = "from cloud_agent.application.conversation_access import"


@pytest.mark.parametrize(
    "source",
    [
        # The answer is thrown away.
        f"{_FROM} account_access\nasync def f():\n    await account_access(o, u)",
        # Only a denied one is looked at.
        f"{_FROM} Denied, account_access\nasync def f():\n    a = await account_access(o, u)\n"
        "    if isinstance(a, Denied):\n        raise a.reason",
        # Under another name, and as an attribute.
        f"{_FROM} account_access as may\nasync def f():\n    a = await may(o, u)",
        "from cloud_agent.application import conversation_access as ca\nasync def f():\n"
        "    a = await ca.environment_access(b, u, i)",
        "import cloud_agent.application.conversation_access\nasync def f():\n    return await "
        "cloud_agent.application.conversation_access.repository_access(r, u)",
        # Required on one of two ways only.
        f"{_FROM} account_access, require_allowed\nasync def f():\n"
        "    a = await account_access(o, u)\n    if x:\n        require_allowed(a)",
        # Required before it was asked again.
        f"{_FROM} account_access, require_allowed\nasync def f():\n    require_allowed(a)\n"
        "    a = await account_access(o, u)",
        # Lost to a second answer of the same name.
        f"{_FROM} account_access, require_allowed\nasync def f():\n"
        "    a = await account_access(o, u)\n    a = Allowed()\n    require_allowed(a)",
        # Another answer is required.
        f"{_FROM} account_access, require_allowed\nasync def f():\n"
        "    a = await account_access(o, u)\n    require_allowed(b)",
        # Handed on, where nobody can see what becomes of it.
        f"{_FROM} account_access\nask = account_access",
        f"{_FROM} account_access\nasync def f():\n    await gather(account_access(o, u))",
    ],
)
def test_the_rule_refuses_an_ask_that_an_unknown_answer_passes(source: str) -> None:
    named, unrequired = _asks_and_unrequired(source)

    assert len(named) == 1
    assert len(unrequired) == 1


@pytest.mark.parametrize(
    "source",
    [
        f"{_FROM} account_access as may, require_allowed as must\nasync def f():\n"
        "    must(await may(o, u))",
        "from cloud_agent.application import conversation_access as ca\nasync def f():\n"
        "    if x:\n        a = await ca.account_access(o, u)\n"
        "        if isinstance(a, ca.Denied):\n            return False\n"
        "        ca.require_allowed(a)",
    ],
)
def test_the_rule_accepts_an_answer_that_has_to_allow(source: str) -> None:
    assert _asks_and_unrequired(source) == ({"account_access"}, [])


def test_every_ask_has_to_be_allowed_before_its_asker_goes_on() -> None:
    """An answer raises nothing by itself, so one that nobody requires would allow everything."""
    asked, unrequired = set(), []
    package = Path(cloud_agent.__file__).parent
    for path in sorted(package.rglob("*.py")):
        source = path.read_text("utf-8")
        if path.name == "conversation_access.py" or not any(ask in source for ask in _ASKS):
            continue
        named, lines = _asks_and_unrequired(source)
        asked |= named
        unrequired += [f"{path.relative_to(package)}:{line}" for line in lines]
    assert asked == _ASKS
    assert not unrequired, "give the answer to require_allowed() in the block of the ask"
