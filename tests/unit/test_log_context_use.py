"""How the backend may use ``log_context``, read from its source.

A ``bind`` ends with its ``with`` block, so one that is only called gives no line an id. One
around a ``yield`` gives the lines of whoever reads the generator its ids, unless the generator
is a context manager.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.routing import APIRoute

from cloud_agent.app import (
    create_app,
    create_github_relay_app,
    create_mcp_app,
    create_model_relay_app,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

    from fastapi import FastAPI
    from fastapi.dependencies.models import Dependant

BACKEND = Path(__file__).resolve().parents[2] / "apps/backend"
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_CONTEXT_MANAGERS = {"contextmanager", "asynccontextmanager"}


def _name(node: ast.expr) -> str:
    """The last part of a possibly dotted name, called or not."""
    if isinstance(node, ast.Call):
        node = node.func
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


_MODULE = "cloud_agent_shared.log_context"


def _mentions(tree: ast.Module, function: str) -> list[ast.expr]:
    """Each mention of that function of ``log_context`` after its import, under any name."""
    modules, functions = {_MODULE}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {
                alias.asname + _MODULE.removeprefix(alias.name)
                for alias in node.names
                if alias.asname and f"{_MODULE}.".startswith(f"{alias.name}.")
            }
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = alias.asname or alias.name
                if f"{node.module}.{alias.name}" == _MODULE:
                    modules.add(name)
                if f"{node.module}.{alias.name}" == f"{_MODULE}.{function}":
                    functions.add(name)
    return [
        node
        for node in ast.walk(tree)
        if (isinstance(node, ast.Name) and node.id in functions)
        or (
            isinstance(node, ast.Attribute)
            and node.attr == function
            and ast.unparse(node.value) in modules
        )
    ]


def _own(nodes: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """The nodes and what is in them, without the functions defined there."""
    for node in nodes:
        yield node
        if not isinstance(node, _FUNCTIONS):
            yield from _own(ast.iter_child_nodes(node))


def _misuses(source: str) -> list[str]:
    tree = ast.parse(source)
    binds = {id(node): node for node in _mentions(tree, "bind")}
    managers = {
        id(inner)
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        and any(_name(decorator) in _CONTEXT_MANAGERS for decorator in function.decorator_list)
        for inner in _own(function.body)
    }
    entered, found = set(), []
    for block in ast.walk(tree):
        if not isinstance(block, ast.With):
            continue
        held = {
            id(item.context_expr.func)
            for item in block.items
            if isinstance(item.context_expr, ast.Call)
        } & binds.keys()
        entered |= held
        if held and id(block) not in managers:
            found += [
                f"{node.lineno}: a yield inside the bind of line {block.lineno}"
                for node in _own(block.body)
                if isinstance(node, ast.Yield | ast.YieldFrom)
            ]
    return found + [
        f"{node.lineno}: a bind that no with statement enters"
        for key, node in binds.items()
        if key not in entered
    ]


def test_every_bind_is_entered_and_none_surrounds_a_yield() -> None:
    used = 0
    problems = []
    for path in sorted(BACKEND.rglob("*.py")):
        source = path.read_text()
        if "log_context" not in source:
            continue  # Any import of it names it, and parsing every module takes seconds.
        used += len(_mentions(ast.parse(source), "bind"))
        problems += [f"{path.relative_to(BACKEND)}:{each}" for each in _misuses(source)]
    assert problems == []
    assert used > 0


_IMPORTS = (
    "from cloud_agent_shared import log_context\nfrom cloud_agent_shared.log_context import bind\n"
)


def test_the_source_check_finds_a_misuse() -> None:
    wrong = []
    for source, said in [
        ("def f():\n with bind(job_id='a'):\n  work()", []),
        ("def f():\n with lock, log_context.bind(job_id='a'):\n  work()", []),
        ("def f():\n bind(job_id='a')", ["a bind that no with"]),
        ("def f():\n log_context.bind(job_id='a').__enter__()", ["a bind that no with"]),
        ("@bind(job_id='a')\ndef f(): ...", ["a bind that no with"]),
        ("held = bind", ["a bind that no with"]),
        ("def f():\n with bind(job_id='a'):\n  yield 1", ["a yield inside"]),
        ("async def f():\n with bind(job_id='a'):\n  for x in y:\n   yield x", ["a yield inside"]),
        ("def f():\n with log_context.bind(job_id='a'):\n  yield from g()", ["a yield inside"]),
        ("@contextmanager\ndef f():\n with bind(job_id='a'):\n  yield", []),
        ("@contextlib.asynccontextmanager\nasync def f():\n with bind(job_id='a'):\n  yield", []),
        ("def f():\n with bind(job_id='a'):\n  def g():\n   yield 1\n  work(g)", []),
        (
            "@contextmanager\ndef f():\n def g():\n  with bind(job_id='a'):\n   yield 1\n yield g",
            ["a yield inside"],
        ),
    ]:
        found = _misuses(_IMPORTS + source)
        if len(found) != len(said) or not all(map(str.__contains__, found, said)):
            wrong.append((source, found))
    assert not wrong


def test_the_source_check_finds_a_function_under_any_name() -> None:
    others = "seen.add(1)\nids.bind()\nlog_context.bind()"
    wrong = []
    for imported, named in [
        ("from cloud_agent_shared import log_context", "log_context.add"),
        ("from cloud_agent_shared import log_context as ids", "ids.add"),
        ("from cloud_agent_shared.log_context import add", "add"),
        ("from cloud_agent_shared.log_context import add as name_work", "name_work"),
        ("import cloud_agent_shared.log_context", "cloud_agent_shared.log_context.add"),
        ("import cloud_agent_shared.log_context as ids", "ids.add"),
        ("import cloud_agent_shared as shared", "shared.log_context.add"),
    ]:
        found = _mentions(ast.parse(f"{imported}\n{others}\n{named}(job_id='a')"), "add")
        if [ast.unparse(each) for each in found] != [named]:
            wrong.append((imported, named))
    assert not wrong


#: What FastAPI calls for one route: its path, the route itself, and each of its dependencies.
_Route = tuple[str, "Callable[..., object]", "list[Callable[..., object]]"]


def _routes(router: Any, prefix: str = "", before: Sequence[Any] = ()) -> Iterator[_Route]:
    for entry in router.routes:
        if isinstance(entry, APIRoute):
            around = [each.dependency for each in before]
            yield prefix + entry.path, entry.endpoint, [*around, *_dependencies(entry.dependant)]
        elif (included := getattr(entry, "original_router", None)) is not None:
            context = entry.include_context
            yield from _routes(
                included, prefix + (context.prefix or ""), [*before, *(context.dependencies or ())]
            )


def _dependencies(dependant: Dependant) -> Iterator[Callable[..., object]]:
    for each in dependant.dependencies:
        assert each.call is not None
        yield each.call
        yield from _dependencies(each)


@pytest.fixture(scope="module")
def names_work() -> Callable[[Callable[..., object]], bool]:
    """Whether a function of the API or a relay calls ``add``, itself or through another.

    By name, so a function that does not is found, and which ids another adds is not checked.
    """
    calls: dict[str, set[str]] = {}
    adding: set[str] = set()
    routes = BACKEND / "cloud_agent"
    for path in sorted([*(routes / "api").glob("*.py"), *(routes / "relays").rglob("*.py")]):
        tree = ast.parse(path.read_text())
        adds = {id(node) for node in _mentions(tree, "add")}
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            inside = list(ast.walk(function))
            called = {_name(node.func) for node in inside if isinstance(node, ast.Call)}
            calls.setdefault(function.name, set()).update(called)
            if any(id(node) in adds for node in inside):
                adding.add(function.name)

    def reaches(name: str, seen: set[str]) -> bool:
        if name in adding:
            return True
        seen.add(name)
        return any(reaches(each, seen) for each in calls.get(name, set()) - seen)

    return lambda function: reaches(getattr(function, "__name__", ""), set())


def test_every_route_of_a_job_or_a_conversation_names_it(names_work: Any) -> None:
    routes = [
        (path, route)
        for path, route, _dependencies in _routes(create_app().router)
        if path.startswith("/v1/")
        and not path.startswith("/v1/admin/")
        and any(each in path for each in ("{job_id}", "{turn_id}", "{task_id}"))
    ]
    assert len(routes) > 80
    assert [path for path, route in routes if not names_work(route)] == []


@pytest.mark.parametrize(
    ("create", "at_least"),
    [
        (create_app, 80),
        (create_mcp_app, 1),
        (create_github_relay_app, 1),
        (create_model_relay_app, 1),
    ],
)
def test_work_is_named_in_the_requests_own_task(
    names_work: Any, create: Callable[[], FastAPI], at_least: int
) -> None:
    """FastAPI runs a route or a dependency that is no coroutine function on a thread.

    An id added there does not reach the request's other lines.
    """
    naming = [
        (path, function)
        for path, route, dependencies in _routes(create().router)
        for function in (route, *dependencies)
        if names_work(function)
    ]
    assert len(naming) >= at_least
    assert [
        (path, function.__name__)
        for path, function in naming
        if not inspect.iscoroutinefunction(function)
    ] == []
