"""What one pasted configuration costs to read is bounded.

The import read a paste of any length, and reading a dotted key costs tomllib
the square of its parts: a single TOML key of 16,000 parts, a 32 KB paste, took
it seconds and about a gigabyte. A paste is now at most 65,536 characters, and
a line of a TOML paste at most 64 dots, which bounds every key, since a key
never spans lines. A configuration a person has fits both: every server they
use fits in a few kilobytes, and a server's lines hold a few dots. A list of
many addresses on one line does not fit, and its refusal says to split it, or
to paste that server as JSON, which is read without the bound.
"""

from __future__ import annotations

import json

import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore
from tests.unit.test_mcp_import_unstorable_text import _client, _message, _post

_LONGEST = 65_536
_SERVERS = json.dumps({"mcpServers": {"docs": {"url": "https://docs.example.com/mcp"}}})
_TOML_SERVERS = '[mcp_servers.docs]\nurl = "https://docs.example.com/mcp"\n'

#: An argument list of 32 addresses: one line of 64 dots, the most one line may hold.
_HOSTS = [f"h{index}.example.com" for index in range(32)]
_TOML_WIKI = '[mcp_servers.wiki]\ncommand = "wiki"\nargs = ' + json.dumps(_HOSTS) + "\n"
#: The refusal of a TOML line of more dots, which names the line.
_CROWDED = (
    "line {line} holds more than 64 dots, more than the import reads in one line of TOML; "
    "split it across lines, for example one list item per line, or paste that server as JSON, "
    "which this limit does not apply to"
)


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the deployment a key, so a save can seal what it needs to."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


def test_a_paste_as_long_as_the_import_reads_is_read() -> None:
    text = _SERVERS + " " * (_LONGEST - len(_SERVERS))

    response = _post(_client(FakeStore()), {"text": text})

    assert response.status_code == 200
    assert [draft["label"] for draft in response.json()["drafts"]] == ["docs"]


@pytest.mark.parametrize("save", [False, True], ids=["preview", "save"])
def test_a_longer_paste_is_refused_before_it_is_read(save: bool) -> None:
    store = FakeStore()
    text = _SERVERS + " " * (_LONGEST + 1 - len(_SERVERS))

    response = _post(_client(store), {"text": text, "save": save})

    assert response.status_code == 400
    assert _message(response) == (
        "that configuration is longer than 65,536 characters; "
        "paste only the part that lists the MCP servers"
    )
    assert store.connections == {}


def test_a_toml_line_of_as_many_dots_as_the_import_reads_is_read() -> None:
    text = _TOML_SERVERS + _TOML_WIKI
    assert max(line.count(".") for line in text.split("\n")) == 64

    response = _post(_client(FakeStore()), {"text": text, "format_hint": "toml"})

    assert response.status_code == 200
    drafts = response.json()["drafts"]
    assert [draft["label"] for draft in drafts] == ["docs", "wiki"]
    assert drafts[1]["argv"] == ["wiki", *_HOSTS]


@pytest.mark.parametrize("save", [False, True], ids=["preview", "save"])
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
def test_a_toml_line_of_more_dots_is_refused_before_it_is_parsed(
    text: str, line: int, save: bool
) -> None:
    store = FakeStore()

    response = _post(_client(store), {"text": text, "format_hint": "toml", "save": save})

    assert response.status_code == 400
    assert _message(response) == _CROWDED.format(line=line)
    assert store.connections == {}


def test_a_crowded_line_is_named_after_why_the_paste_is_not_json() -> None:
    """Without a format, JSON is tried first; the line is what to change, if it is TOML."""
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
    as_json = json.dumps(
        {"mcpServers": {"wiki": {"command": "wiki", "env": {"NO_PROXY": no_proxy}}}}
    )

    refused = _post(_client(FakeStore()), {"text": text, "format_hint": "toml"})
    read = _post(_client(FakeStore()), {"text": as_json})

    assert refused.status_code == 400
    assert _message(refused) == (
        "line 5 holds more than 64 dots, more than the import reads in one line of TOML; "
        "split it across lines, for example one list item per line, or paste that server as "
        "JSON, which this limit does not apply to"
    )
    assert read.status_code == 200
    assert [draft["label"] for draft in read.json()["drafts"]] == ["wiki"]


@pytest.mark.parametrize(
    ("before", "line"), [("", 1), (" \n\t", 2)], ids=["at-the-start", "after-whitespace"]
)
def test_a_broken_json_paste_leads_with_what_json_says(before: str, line: int) -> None:
    """A paste that opens with "{" is JSON, so JSON's error comes before the line's."""
    hosts = [f"h{index}.example.com" for index in range(1_000)]
    servers = {"mcpServers": {"wiki": {"command": "wiki", "args": hosts}}}
    text = before + json.dumps(servers)[:-1] + ",}"
    with pytest.raises(json.JSONDecodeError) as broken:
        json.loads(text)

    response = _post(_client(FakeStore()), {"text": text})

    assert response.status_code == 400
    assert _message(response) == (
        f"that is neither a JSON nor a TOML MCP configuration (json: {broken.value}; "
        f"toml: {_CROWDED.format(line=line)})"
    )


def test_a_json_paste_is_not_held_to_the_toml_bound() -> None:
    """JSON costs its parser no more for a crowded line, so it is read as before."""
    hosts = [f"h{index}.example.com" for index in range(1_000)]
    text = json.dumps({"mcpServers": {"wiki": {"command": "wiki", "args": hosts}}})

    response = _post(_client(FakeStore()), {"text": text})

    assert response.status_code == 200
    assert response.json()["drafts"][0]["argv"] == ["wiki", *hosts]
