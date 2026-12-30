"""Only ``outbound`` builds an HTTP client or opens a connection to an outside address.

``apps/backend/architecture.toml`` lists the control plane's modules that open their own, with the
reason of each. The list only gets shorter: a new module fails, and so do one that no longer opens a
connection and a limit that is not the list's length.
"""

from __future__ import annotations

import ast
import tomllib
from typing import TYPE_CHECKING

import pytest
from scripts import render_layers

if TYPE_CHECKING:
    from collections.abc import Iterator

MAP = str(render_layers.LAYERS.relative_to(render_layers.ROOT))

#: What opens a connection, by its full name.
_OPENS = {
    *(f"httpx.{name}" for name in ("AsyncClient", "Client", "AsyncHTTPTransport", "HTTPTransport")),
    *(f"httpx.{name}" for name in ("get", "head", "options", "post", "put", "patch", "delete")),
    *("httpx.request", "httpx.stream"),
    *("httpcore.AsyncConnectionPool", "httpcore.ConnectionPool", "httpcore.request"),
    *("httpcore.AsyncHTTPProxy", "httpcore.HTTPProxy", "httpcore.stream"),
    *("socket.socket", "socket.create_connection", "asyncio.open_connection"),
    *("smtplib.SMTP", "smtplib.SMTP_SSL", "smtplib.LMTP", "anyio.connect_tcp"),
    *("boto3.client", "boto3.resource", "boto3.Session"),
    "sigstore.verify.Verifier.production",
}
#: Libraries that are only for requests: whatever is used of them counts.
_ONLY_FOR_REQUESTS = (
    *("urllib.request.", "http.client.", "requests.", "aiohttp.", "urllib3.", "websockets."),
)
#: What an event loop opens a connection with.
_LOOP_OPENS = frozenset({"create_connection", "sock_connect"})


def _full_names(tree: ast.AST) -> dict[str, str]:
    """What each imported name stands for."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                first = alias.name.partition(".")[0]
                names[alias.asname or first] = alias.name if alias.asname else first
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _values(node: ast.AST) -> Iterator[ast.expr]:
    """Every name in ``node`` that is used as a value: called, handed on or a default.

    One that only says a type is left out: an annotation, or what ``isinstance`` compares with.
    """
    for field, value in ast.iter_fields(node):
        if field in {"annotation", "returns"}:
            continue
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.Name | ast.Attribute):
                yield child
            if isinstance(child, ast.AST) and not _compares_types(child):
                yield from _values(child)


def _compares_types(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "isinstance"
    )


def _is_loop(node: ast.expr) -> bool:
    """Whether ``node`` is an event loop: the call that gives it, or a name for one."""
    if isinstance(node, ast.Call):
        node = node.func
        return isinstance(node, ast.Attribute | ast.Name) and _last(node).endswith("_loop")
    return isinstance(node, ast.Attribute | ast.Name) and _last(node).endswith("loop")


def _last(node: ast.Attribute | ast.Name) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id


def connections(source: str) -> set[str]:
    """What ``source`` opens connections with, by full name."""
    tree = ast.parse(source)
    names = _full_names(tree)
    found = set()
    for value in _values(tree):
        attributes: list[str] = []
        if isinstance(value, ast.Attribute) and value.attr in _LOOP_OPENS and _is_loop(value.value):
            found.add(f"loop.{value.attr}")
        while isinstance(value, ast.Attribute):
            attributes.append(value.attr)
            value = value.value
        if isinstance(value, ast.Name) and value.id in names:
            name = ".".join((names[value.id], *reversed(attributes)))
            if name in _OPENS or name.startswith(_ONLY_FOR_REQUESTS):
                found.add(name)
    return found


def problems(opened: dict[str, set[str]], listed: list[str], limit: int) -> list[str]:
    """What breaks the rule, each as one sentence that says what to do."""
    wrong = [
        f"{module} uses {', '.join(sorted(calls))}: take its client from `cloud_agent.outbound`."
        for module, calls in sorted(opened.items())
        if calls and module not in listed
    ]
    wrong += [
        f"Delete {module} from own_connections in {MAP}: it opens no connection now."
        for module in listed
        if not opened.get(module)
    ]
    if len(listed) > limit:
        wrong.append(
            f"own_connections in {MAP} lists {len(listed)} modules and may list {limit}: "
            "do not raise the limit."
        )
    elif len(listed) < limit:
        wrong.append(
            f"own_connections in {MAP} lists {len(listed)} modules: "
            f"lower max_exceptions from {limit} to {len(listed)}."
        )
    return wrong


def test_only_outbound_opens_connections() -> None:
    root = render_layers.LAYERS.parent / "cloud_agent"
    opened = {}
    for path in root.rglob("*.py"):
        parts = path.relative_to(root).with_suffix("").parts
        if parts[0] != "outbound":
            opened[".".join(parts)] = connections(path.read_text(encoding="utf-8"))
    own = tomllib.loads(render_layers.LAYERS.read_text())["control_plane"]["own_connections"]
    wrong = problems(opened, own["modules"], own["max_exceptions"])
    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("import httpx\nhttpx.AsyncClient(timeout=5)", {"httpx.AsyncClient"}),
        (
            "import httpx as h\nasync def f():\n    async with h.AsyncClient(): ...",
            {"httpx.AsyncClient"},
        ),
        ("from httpx import Client as C\nC()", {"httpx.Client"}),
        ("def f():\n    import httpx\n    return httpx.get('https://a')", {"httpx.get"}),
        ("import httpx\npartial(httpx.AsyncClient, timeout=5)", {"httpx.AsyncClient"}),
        ("import urllib.request\nto_thread(urllib.request.urlopen, u)", {"urllib.request.urlopen"}),
        ("from urllib import request\nrequest.urlopen(u)", {"urllib.request.urlopen"}),
        ("import httpx\ndef f(build=httpx.AsyncClient): ...", {"httpx.AsyncClient"}),
        ("import asyncio\nasyncio.open_connection('a', 1)", {"asyncio.open_connection"}),
        ("import socket\nsocket.socket()", {"socket.socket"}),
        ("import anyio\nanyio.connect_tcp('a', 1)", {"anyio.connect_tcp"}),
        (
            "from websockets.asyncio.client import connect\nconnect('wss://a')",
            {"websockets.asyncio.client.connect"},
        ),
        (
            "import asyncio\nasyncio.get_running_loop().create_connection(p, 'a', 1)",
            {"loop.create_connection"},
        ),
        ("def f(loop): return loop.sock_connect(s, a)", {"loop.sock_connect"}),
        ("def f(commands): return commands.create_connection(payload)", set()),
        ("import httpx\ndef f(c: httpx.AsyncClient): isinstance(c, httpx.AsyncClient)", set()),
        ("import httpx\nhttpx.Timeout(5)\nraise httpx.ConnectError('a')", set()),
        ("import socket\nsocket.create_server(('', 1))\nsocket.getaddrinfo('a', 1)", set()),
        ("from starlette import requests\nrequests.Request(s)", set()),
    ],
)
def test_each_way_to_open_a_connection_is_seen(source: str, found: set[str]) -> None:
    assert connections(source) == found


@pytest.mark.parametrize(
    ("opened", "listed", "expected"),
    [
        ({"a": {"httpx.get"}, "b": set()}, ["a"], []),
        ({"a": {"httpx.get"}}, [], ["a uses httpx.get"]),
        ({"a": set()}, ["a"], ["Delete a from own_connections"]),
        ({}, ["gone"], ["Delete gone from own_connections"]),
        ({"a": {"x"}, "b": {"x"}}, ["a", "b"], ["lists 2 modules and may list 1"]),
    ],
)
def test_each_break_is_reported(
    opened: dict[str, set[str]], listed: list[str], expected: list[str]
) -> None:
    wrong = problems(opened, listed, limit=min(1, len(listed)))
    assert len(wrong) == len(expected)
    assert all(part in sentence for part, sentence in zip(expected, wrong, strict=True))


def test_a_free_place_is_reported() -> None:
    """A limit above the list's length would let a new module in unnoticed."""
    wrong = problems({}, [], limit=1)
    assert len(wrong) == 1
    assert "lower max_exceptions from 1 to 0" in wrong[0]
