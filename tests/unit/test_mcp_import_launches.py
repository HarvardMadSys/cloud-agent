"""A pasted server the sandbox cannot run is named with its reason, and the others are added."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore, _client, _seed

from cloud_agent.mcp import package_pins
from cloud_agent.mcp.launch import check_launch, plain_args
from cloud_agent.mcp.models import (
    ConnectionConfig,
    ExecutionLocation,
    LaunchSpec,
    McpConnection,
    Transport,
)
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.mcp.sandbox_servers import sandbox_mcp_server
from cloud_agent_shared.sandbox_mcp import MAX_SECRET_BYTES

_IMPORT = "/v1/agent/mcp/connections/import"
_BROWSER = {"command": "npx", "args": ["-y", "@playwright/mcp@latest"]}


@pytest.fixture(autouse=True)
def _setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)

    def serve(request: httpx.Request) -> httpx.Response:
        release = {"version": "1.2.3"}
        return httpx.Response(
            200, json={"info": release} if "pypi" in str(request.url) else release
        )

    releases = package_pins.Releases(transport=httpx.MockTransport(serve))
    monkeypatch.setattr(package_pins, "releases", releases)


def _paste(**servers: Any) -> str:
    return json.dumps({"mcpServers": servers})


@pytest.mark.parametrize(
    ("other", "reason"),
    [
        ({"command": "docker", "args": ["run", "-i", "mcp/fetch"]}, "not 'docker'"),
        ({"command": "cmd", "args": ["/c", "npx", "-y", "x"]}, "not 'cmd'"),
        ({"command": "uvx", "args": ["--with", "a", "x"]}, "the option '--with'"),
        ({"command": "uvx", "args": ["--from", "git+https://example.com/a/b", "b"]}, "pin 'git+"),
        ({"command": "npx", "args": ["x@^1.2"]}, "name one release of x, for example x@1.2.3"),
        ({**_BROWSER, "env": {"PATH": "/opt/bin"}}, "cannot set PATH"),
        ({**_BROWSER, "env": {"KEY": "k" * (MAX_SECRET_BYTES + 1)}}, "at most 32768 bytes"),
        ({"url": "http://127.0.0.1/mcp"}, ""),
        ({"url": "https://a.example.com", "headers": {"Authorization": "Bearer a\nb"}}, ""),
    ],
    ids=["docker", "cmd", "with", "git", "range", "reserved", "long-key", "address", "header"],
)
def test_a_server_that_cannot_run_is_named_and_the_others_are_saved(
    other: dict[str, Any], reason: str
) -> None:
    text = _paste(browser=_BROWSER, wiki={"url": "https://mcp.example.com/mcp"}, other=other)
    store = FakeStore()
    with _client(store) as client:
        preview = client.post(_IMPORT, json={"text": text})
        saved = client.post(_IMPORT, json={"text": text, "save": True})

    for answer in (preview, saved):
        assert answer.status_code == 200, answer.text
        assert [draft["label"] for draft in answer.json()["drafts"]] == ["browser", "wiki"]
        (rejected,) = answer.json()["rejected"]
        assert rejected["name"] == "other"
        assert reason in rejected["reason"]
    assert [row["label"] for row in store.connections.values()] == ["browser", "wiki"]


def test_a_credential_typed_in_that_no_header_can_carry_is_refused_with_its_server() -> None:
    entry = {"url": "https://a.example.com/mcp", "headers": {"Authorization": "Bearer ${env:KEY}"}}
    body = {
        "text": _paste(docs=entry),
        "save": True,
        "server_secrets": {"docs": {"Authorization": "one\ntwo"}},
    }
    with _client(FakeStore()) as client:
        saved = client.post(_IMPORT, json=body)
    assert saved.status_code == 400
    assert saved.json()["detail"]["error"]["message"].startswith("docs: ")


@pytest.mark.parametrize(
    ("command", "args", "stored"),
    [
        ("npx", ["--package=a", "-y", "a-server"], ["--package", "a@1.2.3", "-y", "a-server"]),
        ("npx", ["-y", "--package=@s/a@latest", "a"], ["-y", "--package", "@s/a@1.2.3", "a"]),
        ("uvx", ["--from=a", "serve"], ["--from", "a==1.2.3", "serve"]),
        ("npx", ["--no-install", "a@1.0.0", "--port", "80"], ["a@1.0.0", "--port", "80"]),
        ("npx", ["--no-audit", "-y", "--no-fund", "a"], ["-y", "a@1.2.3"]),
        ("npx", ["a", "--no-audit", "--package=b"], ["a@1.2.3", "--no-audit", "--package=b"]),
    ],
)
def test_an_option_is_stored_as_the_runner_and_the_sandbox_read_it(
    command: str, args: list[str], stored: list[str]
) -> None:
    store = FakeStore()
    with _client(store) as client:
        text = _paste(tasks={"command": command, "args": args})
        saved = client.post(_IMPORT, json={"text": text, "save": True})
    assert saved.json()["rejected"] == []
    (row,) = store.connections.values()
    assert row["launch_spec"]["args"] == stored


@pytest.mark.parametrize(
    "args",
    [
        ("--registry", "--no-audit", "a@1.0.0"),
        ("--", "--no-audit", "--package=b"),
        ("-p", "a@1.0.0", "a", "--package=b"),
        ("--package",),
        ("--call=x", "a@1.0.0"),
    ],
)
def test_other_arguments_are_left_as_they_are(args: tuple[str, ...]) -> None:
    assert plain_args("npx", args) == args


_OLD_ARGS = ("--no-audit", "a@1.0.0", "--port", "80")


def test_a_launch_saved_with_such_an_option_starts_without_it() -> None:
    launch = LaunchSpec(command="npx", args=_OLD_ARGS)
    config = ConnectionConfig(
        transport=Transport.STDIO, location=ExecutionLocation.SANDBOX, launch=launch
    )
    connection = McpConnection(connection_id="7", user_id="u", label="x", config=config)
    server = sandbox_mcp_server(connection, "tasks")
    assert server is not None
    assert server.args == ("a@1.0.0", "--port", "80")
    check_launch(LaunchSpec(command="npx", args=server.args))


def test_an_edit_of_such_a_launch_keeps_its_keys() -> None:
    store = FakeStore()
    env = {"API_KEY": "secret://API_KEY"}
    sealed = mcp_cipher().encrypt("0123456789")
    launch = {"command": "npx", "args": list(_OLD_ARGS), "env": env, "cwd": None, "mounts": []}
    connection_id = _seed(
        store,
        transport="stdio",
        location="sandbox",
        url=None,
        launch_spec={**launch, "env_secrets": {"API_KEY": sealed}},
        auth_kind="none",
        auth_config={},
        access_token_ciphertext=None,
    )
    launch["args"] = ["--no-audit", "a@1.0.1", "--port", "80"]
    with _client(store) as client:
        response = client.patch(
            f"/v1/agent/mcp/connections/{connection_id}",
            json={"expected_config_revision": 1, "launch": launch},
        )
    assert response.status_code == 200, response.text
    stored = store.connections[connection_id]["launch_spec"]
    assert stored["args"] == ["a@1.0.1", "--port", "80"]
    assert stored["env_secrets"] == {"API_KEY": sealed}


def test_a_pypi_release_is_asked_for_as_uvx_writes_it() -> None:
    body = {
        "label": "Fetch",
        "transport": "stdio",
        "location": "sandbox",
        "auth_kind": "none",
        "launch": {"command": "uvx", "args": ["fetch==latest"]},
    }
    with _client(FakeStore()) as client:
        response = client.post("/v1/agent/mcp/connections", json=body)
    assert "for example fetch==1.2.3" in response.json()["detail"]["error"]["message"]


@pytest.mark.parametrize("name", ["Cookie", "Proxy-Authorization"])
def test_a_header_no_connection_can_carry_is_refused_before_its_value_is_given(name: str) -> None:
    entry = {"url": "https://a.example.com/mcp", "headers": {name: "${env:VALUE}"}}
    with _client(FakeStore()) as client:
        preview = client.post(_IMPORT, json={"text": _paste(docs=entry)})
    assert preview.json()["drafts"] == []
    (rejected,) = preview.json()["rejected"]
    assert rejected["name"] == "docs"


def test_a_save_adds_only_the_servers_the_owner_was_shown() -> None:
    """A lookup that failed at the preview may answer at the save."""
    text = _paste(browser=_BROWSER, late={"command": "npx", "args": ["late"]})
    store = FakeStore()
    with _client(store) as client:
        saved = client.post(_IMPORT, json={"text": text, "save": True, "servers": ["browser"]})
    assert [draft["label"] for draft in saved.json()["drafts"]] == ["browser"]
    assert [row["label"] for row in store.connections.values()] == ["browser"]


def test_an_entry_that_differs_in_more_than_its_key_and_release_is_another_server() -> None:
    first = {"command": "npx", "args": ["a@1.0.0"], "env": {"API_KEY": "0123456789", "MODE": "x"}}
    changed: list[dict[str, Any]] = [
        {**first, "args": ["b@1.0.0"]},
        {**first, "args": ["a@1.0.0", "--all"]},
        {**first, "env": {**first["env"], "MODE": "y"}},
        {**first, "env": {"API_KEY": "0123456789"}},
        {"url": "https://a.example.com/mcp"},
    ]
    with _client(FakeStore()) as client:
        client.post(_IMPORT, json={"text": _paste(tasks=first), "save": True})
        for entry in changed:
            assert not client.post(_IMPORT, json={"text": _paste(tasks=entry)}).json()["rejected"]
        renamed = client.post(_IMPORT, json={"text": _paste(more=first)})
    assert renamed.json()["rejected"] == []
