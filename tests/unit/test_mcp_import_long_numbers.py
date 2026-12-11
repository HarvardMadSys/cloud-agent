"""A pasted number too long to write out is refused, not answered with a 500.

TOML reads a hexadecimal, octal or binary integer of any length, but Python
writes out no integer of more than 4,300 decimal digits: ``str()`` raises
``ValueError`` instead. The import writes out each argument, header and
environment value it keeps, and each input's id, so a Codex configuration
holding such a number got a 500, for a preview and a save alike. A server
holding one is now rejected like any other entry the import cannot read, and
the rest of the paste is kept. An input holding one refuses the paste, since an
input can serve every server.
"""

from __future__ import annotations

import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore
from tests.unit.test_mcp_import_unstorable_text import _client, _message, _post

_DOCS = '[mcp_servers.docs]\nurl = "https://docs.example.com/mcp"\n'
_WIKI = '[mcp_servers.wiki]\ncommand = "npx"\n'
_ARGS = 'args = ["-y", "@scope/wiki@1.0.0"]\n'

#: Each way TOML spells an integer it reads at any length, past the 4,300
#: decimal digits Python writes out.
NUMBERS = [
    pytest.param("0x" + "f" * 4_000, id="hexadecimal"),
    pytest.param("0o" + "7" * 5_000, id="octal"),
    pytest.param("0b" + "1" * 15_000, id="binary"),
]

#: Each place a server's entry holds such a number, written ``NUMBER``, and the
#: field its rejection names.
PLACES = [
    pytest.param(_WIKI + 'args = ["-y", "@scope/wiki@1.0.0", NUMBER]\n', "args", id="argument"),
    pytest.param(_WIKI + _ARGS + "env = { MODE = NUMBER }\n", "env", id="env-value"),
    pytest.param(_WIKI + _ARGS + "env = { MODE = [NUMBER] }\n", "env", id="env-value-holding-it"),
    pytest.param(
        '[mcp_servers.wiki]\nurl = "https://wiki.example.com/mcp"\nheaders = { X-Mode = NUMBER }\n',
        "headers",
        id="header-value",
    ),
]


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the deployment a key, so a save can seal what it needs to."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


@pytest.mark.parametrize("save", [False, True], ids=["preview", "save"])
@pytest.mark.parametrize("number", NUMBERS)
@pytest.mark.parametrize(("server", "field"), PLACES)
def test_a_server_holding_a_number_too_long_to_write_out_is_rejected(
    server: str, field: str, number: str, save: bool
) -> None:
    store = FakeStore()
    text = _DOCS + server.replace("NUMBER", number)

    response = _post(_client(store), {"text": text, "save": save})

    assert response.status_code == 200
    assert [draft["label"] for draft in response.json()["drafts"]] == ["docs"]
    assert response.json()["rejected"] == [
        {"name": "wiki", "reason": f"a number in {field} is too long to read"}
    ]
    assert [row["label"] for row in store.connections.values()] == (["docs"] if save else [])


@pytest.mark.parametrize("save", [False, True], ids=["preview", "save"])
def test_an_input_holding_a_number_too_long_to_write_out_refuses_the_paste(save: bool) -> None:
    store = FakeStore()
    text = "[[inputs]]\nid = 0x" + "f" * 4_000 + '\nvalue = "fast"\n' + _DOCS

    response = _post(_client(store), {"text": text, "save": save})

    assert response.status_code == 400
    assert _message(response) == "a number in inputs is too long to read"
    assert store.connections == {}
