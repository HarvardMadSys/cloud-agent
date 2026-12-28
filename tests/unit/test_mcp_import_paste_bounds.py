"""What one pasted configuration costs to read is bounded."""

from __future__ import annotations

import json

import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore
from tests.unit.test_mcp_import_unstorable_text import _client, _message, _post

_LONGEST = 65_536
_SERVERS = json.dumps({"mcpServers": {"docs": {"url": "https://docs.example.com/mcp"}}})
_TOML_SERVERS = '[mcp_servers.docs]\nurl = "https://docs.example.com/mcp"\n'

#: A pinned package and 31 addresses: one argument list of 64 dots, the most one line may hold.
_HOSTS = [f"h{index}.example.com" for index in range(32)]
_ARGS = ["wiki@1.0.0", *_HOSTS[:31]]
_TOML_WIKI = '[mcp_servers.wiki]\ncommand = "npx"\nargs = ' + json.dumps(_ARGS) + "\n"
_PROGRAM = {"command": "npx", "args": ["wiki@1.0.0"]}
#: The refusal of a TOML line of more dots, which names the line.
_CROWDED = (
    "line {line} holds more than 64 dots, more than the import reads in one line of TOML; "
    "split it across lines, for example one list item per line, or paste that server as JSON, "
    "which this limit does not apply to"
)


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


def test_a_paste_as_long_as_the_import_reads_is_read() -> None:
    text = _SERVERS + " " * (_LONGEST - len(_SERVERS))

    response = _post(_client(FakeStore()), {"text": text})

    assert response.status_code == 200
    assert [draft["label"] for draft in response.json()["drafts"]] == ["docs"]


def test_a_longer_paste_is_refused_before_it_is_read() -> None:
    """Saved, as the parse refuses before a preview or a save."""
    store = FakeStore()
    text = _SERVERS + " " * (_LONGEST + 1 - len(_SERVERS))

    response = _post(_client(store), {"text": text, "save": True})

    assert response.status_code == 400
    assert _message(response) == (
        "that configuration is longer than 65,536 characters; "
        "paste only the part that lists the MCP servers"
    )
    assert store.connections == {}


def test_a_toml_line_of_as_many_dots_as_the_import_reads_is_read() -> None:
    text = _TOML_SERVERS + _TOML_WIKI
    assert max(line.count(".") for line in text.split("\n")) == 64

    response = _post(_client(FakeStore()), {"text": text})

    assert response.status_code == 200
    drafts = response.json()["drafts"]
    assert [draft["label"] for draft in drafts] == ["docs", "wiki"]
    assert drafts[1]["argv"] == ["npx", *_ARGS]


@pytest.mark.parametrize(
    ("text", "line"),
    [
        pytest.param(
            _TOML_SERVERS + _TOML_WIKI.replace("h0.example.com", "h0.example.com."),
            5,
            id="one-dot-more",
        ),
        pytest.param(_TOML_SERVERS + ".".join(["a"] * 2_000) + " = 1\n", 3, id="dotted-key"),
    ],
)
def test_a_toml_line_of_more_dots_is_refused_before_it_is_parsed(text: str, line: int) -> None:
    store = FakeStore()

    response = _post(_client(store), {"text": text, "save": True})

    assert response.status_code == 400
    assert _message(response).startswith(_CROWDED.format(line=line))
    assert store.connections == {}


def test_a_crowded_line_is_named_after_why_the_paste_is_not_json() -> None:
    """JSON is tried first; the line is what to change, if it is TOML."""
    text = _TOML_SERVERS + _TOML_WIKI.replace("h0.example.com", "h0.example.com.")

    response = _post(_client(FakeStore()), {"text": text})

    assert response.status_code == 400
    assert _message(response) == (
        _CROWDED.format(line=5) + " (json: Expecting value: line 1 column 2 (char 1))"
    )


def test_a_crowded_string_is_refused_with_a_way_round_it() -> None:
    """A value in one long string has no list items; the same server pasted as JSON is read."""
    no_proxy = ",".join([*_HOSTS, "h32.example.com"])
    text = _TOML_SERVERS + (
        f'[mcp_servers.wiki]\ncommand = "wiki"\nenv = {{ NO_PROXY = "{no_proxy}" }}\n'
    )
    as_json = json.dumps({"mcpServers": {"wiki": {**_PROGRAM, "env": {"NO_PROXY": no_proxy}}}})

    refused = _post(_client(FakeStore()), {"text": text})
    read = _post(_client(FakeStore()), {"text": as_json})

    assert refused.status_code == 400
    assert _message(refused).startswith(
        "line 5 holds more than 64 dots, more than the import reads in one line of TOML; "
        "split it across lines, for example one list item per line, or paste that server as "
        "JSON, which this limit does not apply to"
    )
    assert read.status_code == 200
    assert [draft["label"] for draft in read.json()["drafts"]] == ["wiki"]


@pytest.mark.parametrize(("before", "line"), [(" \n\t", 2)], ids=["after-whitespace"])
def test_a_broken_json_paste_leads_with_what_json_says(before: str, line: int) -> None:
    """A paste that opens with "{" is JSON, so JSON's error is the one given, not TOML's line."""
    hosts = [f"h{index}.example.com" for index in range(1_000)]
    servers = {"mcpServers": {"wiki": {"command": "wiki", "args": hosts}}}
    text = before + json.dumps(servers)[:-1] + ",}"
    with pytest.raises(json.JSONDecodeError) as broken:
        json.loads(text)

    response = _post(_client(FakeStore()), {"text": text})

    assert response.status_code == 400
    error = broken.value
    assert _message(response) == (
        f"This is not valid JSON. It stops at line {error.lineno}, column {error.colno}: "
        f"{error.msg}."
    )
