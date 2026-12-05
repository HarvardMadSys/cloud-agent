"""A pasted configuration nested too deeply to read is refused as a 400.

Neither JSON nor TOML bounds how deeply a document nests, and ``json.loads`` and
``tomllib`` follow each level with a call of their own: on CPython 3.12 the first
stops near 10,000 levels and the second near 500. A deeper paste raised
``RecursionError``, which the import route answered as a 500, for a preview and a
save alike. It is refused like any other paste the import cannot read.
"""

from __future__ import annotations

import json

import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore
from tests.unit.test_mcp_import_unstorable_text import _client, _message, _post

#: Far deeper than either parser follows.
_TOO_DEEP = 100_000
_SERVERS = '"mcpServers": {"docs": {"url": "https://docs.example.com/mcp"}}'
_TOML_SERVERS = '[mcp_servers.wiki]\ncommand = "npx"\nargs = ["-y", "@scope/wiki@1.0.0"]\n'

#: Each way to nest in each format, past what its parser follows.
DOCUMENTS = [
    pytest.param(
        "{" + _SERVERS + ', "a": ' + "[" * _TOO_DEEP + "]" * _TOO_DEEP + "}", id="json-array"
    ),
    pytest.param(
        "{" + _SERVERS + ', "a": ' + '{"a": ' * _TOO_DEEP + "{}" + "}" * _TOO_DEEP + "}",
        id="json-object",
    ),
    pytest.param(
        "a = " + "[" * _TOO_DEEP + "]" * _TOO_DEEP + "\n" + _TOML_SERVERS, id="toml-array"
    ),
    pytest.param(
        "a = " + "{ a = " * _TOO_DEEP + "1" + " }" * _TOO_DEEP + "\n" + _TOML_SERVERS,
        id="toml-table",
    ),
]


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the deployment a key, so a save can seal what it needs to."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


@pytest.mark.parametrize("save", [False, True], ids=["preview", "save"])
@pytest.mark.parametrize("text", DOCUMENTS)
def test_a_paste_nested_deeper_than_its_parser_reads_is_refused(text: str, save: bool) -> None:
    store = FakeStore()

    response = _post(_client(store), {"text": text, "save": save})

    assert response.status_code == 400
    assert _message(response) == "that configuration is nested too deeply to read"
    assert store.connections == {}


def test_a_paste_nested_past_the_python_stack_but_within_its_parser_is_read() -> None:
    """Nothing after the parse walks the document by recursion: Python's own limit is 1,000."""
    store = FakeStore()
    client = _client(store)
    text = "{" + _SERVERS + ', "a": ' + "[" * 2_000 + "]" * 2_000 + "}"
    json.loads(text)  # within what the parser follows

    preview = _post(client, {"text": text})
    saved = _post(client, {"text": text, "save": True})

    assert preview.status_code == 200
    assert [draft["label"] for draft in preview.json()["drafts"]] == ["docs"]
    assert saved.status_code == 200
    assert [row["label"] for row in store.connections.values()] == ["docs"]
