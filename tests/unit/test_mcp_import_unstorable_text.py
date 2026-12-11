"""A pasted configuration holding text no connection can store is refused as a 400.

Postgres keeps NUL in neither ``text`` nor ``jsonb``, and a surrogate code point
is not UTF-8, so a connection holding either cannot be saved: the insert failed
and the person got a 500, as a preview did when its response could not be
encoded. The check every person's body gets refuses both characters, but a
pasted configuration carries them as escapes (``\\u0000`` in JSON and TOML,
``\\ud800`` in JSON), which become characters only once the import decodes the
text. The import refuses them then, wherever they are in the document, and says
where, before it previews or saves anything.
"""

from __future__ import annotations

import json
import tracemalloc
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from tests.support.storage import OneFake
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore

from cloud_agent.api import mcp_connections
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._parameters import refuse_unstorable_parameters
from cloud_agent.api.deps import get_storage
from cloud_agent.app import install_admin_no_store
from cloud_agent.mcp import config_import

_OWNER = "user-owner"
_IMPORT = "/v1/agent/mcp/connections/import"
_URL = {"url": "https://docs.example.com/mcp"}
_PACKAGE = {"command": "npx", "args": ["-y", "@scope/wiki@1.0.0"]}

#: Each kind of string a pasted configuration holds, built around a character,
#: and where the refusal says it is. A key that holds the character is named with
#: U+FFFD. The storage tier's test saves a plain-column and a secret field of
#: these into PostgreSQL.
FIELDS = [
    pytest.param(lambda c: {"mcpServers": {f"do{c}cs": _URL}}, "mcpServers.do\ufffdcs", id="label"),
    pytest.param(
        lambda c: {"mcpServers": {"docs": {"url": f"https://docs.example.com/{c}"}}},
        "mcpServers.docs.url",
        id="url",
    ),
    pytest.param(
        lambda c: {"mcpServers": {"docs": {**_URL, "headers": {f"X-Api{c}-Key": "abcdefghij"}}}},
        "mcpServers.docs.headers.X-Api\ufffd-Key",
        id="header-name",
    ),
    pytest.param(
        lambda c: {
            "mcpServers": {"docs": {**_URL, "headers": {"Authorization": f"Bearer abcd{c}efgh"}}}
        },
        "mcpServers.docs.headers.Authorization",
        id="header-value",
    ),
    pytest.param(
        lambda c: {"mcpServers": {"wiki": {**_PACKAGE, "command": f"np{c}x"}}},
        "mcpServers.wiki.command",
        id="command",
    ),
    pytest.param(
        lambda c: {"mcpServers": {"wiki": {**_PACKAGE, "args": ["-y", "@scope/wiki@1.0.0", c]}}},
        "mcpServers.wiki.args[2]",
        id="argument",
    ),
    pytest.param(
        lambda c: {"mcpServers": {"wiki": {**_PACKAGE, "env": {f"MO{c}DE": "fast"}}}},
        "mcpServers.wiki.env.MO\ufffdDE",
        id="env-name",
    ),
    pytest.param(
        lambda c: {"mcpServers": {"wiki": {**_PACKAGE, "env": {"MODE": f"a{c}b"}}}},
        "mcpServers.wiki.env.MODE",
        id="env-value",
    ),
    pytest.param(
        lambda c: {"mcpServers": {"wiki": {**_PACKAGE, "env": {"API_KEY": f"abcd{c}efghij"}}}},
        "mcpServers.wiki.env.API_KEY",
        id="secret-env-value",
    ),
    pytest.param(
        lambda c: {
            "inputs": [{"id": "mode", "value": f"a{c}b"}],
            "mcpServers": {"wiki": {**_PACKAGE, "env": {"MODE": "${input:mode}"}}},
        },
        "inputs[0].value",
        id="declared-input",
    ),
    pytest.param(
        lambda c: {"mcpServers": {"docs": _URL}, f"note{c}": "kept nowhere"},
        "note\ufffd",
        id="ignored-key",
    ),
]

#: The characters no connection can store, and how a refusal names each.
CHARACTERS = [
    pytest.param("\x00", "a NUL character", id="nul"),
    pytest.param("\ud800", "half of a surrogate pair", id="surrogate"),
]

#: A Codex configuration, whose TOML escapes a NUL as JSON does (and refuses a
#: surrogate escape itself), and the refusal it gets.
TOML_NUL = (
    "[mcp_servers.wiki]\n"
    'command = "npx"\n'
    'args = ["-y", "@scope/wiki@1.0.0"]\n'
    'env = { MODE = "a\\u0000b" }\n'
)
TOML_NUL_REFUSAL = "mcp_servers.wiki.env.MODE holds a NUL character, which cannot be saved"

#: Deeper than Python's own recursion limit, as a pasted document may be.
_DEEP = 2_000

#: A key of characters that do not print, which Python escapes in ten characters
#: each, and how a refusal shows it: escaped, then cut short.
_ESCAPED_KEY = "\U000e0001" * 100
_ESCAPED_SHOWN = "'" + "\\U000e0001" * 6 + "\\U0\u2026"


def _nested(key: str, depth: int, value: Any) -> dict[str, Any]:
    for _ in range(depth):
        value = {key: value}
    return dict(value)


#: Pastes whose refusal names an unusual place, and the place it names: a long
#: key cut short, however long its escapes, a deep location shown by its ends, a
#: key quoted because bare it would hide or invent a step, and a key or label a
#: TOML paste escapes.
PLACES = [
    pytest.param(
        json.dumps({"mcpServers": {"docs": _URL}, "k" * 50_000: {"x": "\x00"}}),
        "k" * 64 + "\u2026.x",
        id="long-key",
    ),
    pytest.param(
        "{"
        + "".join(f'"k{depth}": {{' for depth in range(_DEEP))
        + '"value": "\\u0000"'
        + "}" * _DEEP
        + ', "mcpServers": {"docs": {"url": "https://docs.example.com/mcp"}}}',
        "k0.k1.k2.k3.k4.k5.k6.k7\u2026.k1993.k1994.k1995.k1996.k1997.k1998.k1999.value",
        id="deep-json",
    ),
    pytest.param(
        "["
        + ".".join(f"k{part}" for part in range(65))
        + "]\n"
        + ".".join(f"k{part}" for part in range(65, 130))
        + ' = "a\\u0000b"\n[mcp_servers.wiki]\ncommand = "npx"\n',
        "k0.k1.k2.k3.k4.k5.k6.k7\u2026.k122.k123.k124.k125.k126.k127.k128.k129",
        id="deep-toml-dotted-key",
    ),
    pytest.param(
        json.dumps({"mcpServers": {"docs": _URL}, **_nested(_ESCAPED_KEY, 20, {"x": "\x00"})}),
        ".".join([_ESCAPED_SHOWN] * 8) + "\u2026" + f".{_ESCAPED_SHOWN}" * 7 + ".x",
        id="keys-that-escape-long",
    ),
    pytest.param(
        json.dumps({"mcpServers": {"docs\u2026": {"url": "https://docs.example.com/\x00"}}}),
        "mcpServers.'docs\u2026'.url",
        id="key-with-an-ellipsis",
    ),
    pytest.param(
        json.dumps({"mcpServers": {"   ": {"url": "https://docs.example.com/\x00"}}}),
        "mcpServers.'   '.url",
        id="key-of-spaces",
    ),
    pytest.param(
        json.dumps({"mcpServers": {"a\n\x1b[31mred": {"url": "https://docs.example.com/\x00"}}}),
        "mcpServers.'a\\n\\x1b[31mred'.url",
        id="key-with-control-characters",
    ),
    pytest.param(
        json.dumps({"mcpServers": {"docs.example": {"url": "https://docs.example.com/\x00"}}}),
        "mcpServers.'docs.example'.url",
        id="key-with-a-dot",
    ),
    pytest.param(
        json.dumps({"": {"x": "\x00"}, "mcpServers": {"docs": _URL}}),
        "''.x",
        id="empty-key-at-the-top",
    ),
    pytest.param(
        '[mcp_servers.wiki]\ncommand = "npx"\nenv = { "MO\\u0000DE" = "fast" }\n',
        "mcp_servers.wiki.env.MO\ufffdDE",
        id="toml-key",
    ),
    pytest.param(
        '[mcp_servers."wi\\u0000ki"]\ncommand = "npx"\n',
        "mcp_servers.wi\ufffdki",
        id="toml-label",
    ),
]


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the deployment a key, so a pasted secret can be sealed at all."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


def _client(store: FakeStore) -> TestClient:
    """The import as the application serves it, behind the check every person's body gets."""
    app = FastAPI(dependencies=[Depends(refuse_unstorable_parameters)])
    install_admin_no_store(app)
    app.include_router(mcp_connections.router)
    app.dependency_overrides[get_storage] = lambda: OneFake(store)
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": _OWNER}
    # An error the route does not answer reaches the person as a 500.
    return TestClient(app, raise_server_exceptions=False)


def _post(client: TestClient, body: dict[str, Any]) -> Any:
    """Send ``body`` as ASCII JSON, a lone surrogate escaped as ``JSON.stringify`` sends it."""
    return client.post(
        _IMPORT, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )


def _message(response: Any) -> str:
    return response.json()["detail"]["error"]["message"]


@pytest.mark.parametrize("save", [False, True], ids=["preview", "save"])
@pytest.mark.parametrize(("character", "what"), CHARACTERS)
@pytest.mark.parametrize(("document", "where"), FIELDS)
def test_a_pasted_string_that_cannot_be_stored_is_refused(
    document: Any, where: str, character: str, what: str, save: bool
) -> None:
    store = FakeStore()
    text = json.dumps(document(character))
    assert character not in text  # an escape, which the body check cannot see

    response = _post(_client(store), {"text": text, "save": save})

    assert response.status_code == 400
    assert _message(response) == f"{where} holds {what}, which cannot be saved"
    assert store.connections == {}


@pytest.mark.parametrize("save", [False, True], ids=["preview", "save"])
def test_a_nul_escaped_in_toml_is_refused(save: bool) -> None:
    store = FakeStore()

    response = _post(_client(store), {"text": TOML_NUL, "save": save})

    assert response.status_code == 400
    assert _message(response) == TOML_NUL_REFUSAL
    assert store.connections == {}


@pytest.mark.parametrize(("text", "where"), PLACES)
def test_a_refusal_names_the_place_in_one_readable_line(text: str, where: str) -> None:
    store = FakeStore()

    response = _post(_client(store), {"text": text})

    assert response.status_code == 400
    assert _message(response) == f"{where} holds a NUL character, which cannot be saved"
    assert store.connections == {}


def test_the_walk_spells_out_a_location_only_to_refuse() -> None:
    """A value used to wait with its location spelled out: a copy of every key above it.

    A 20,000-character key over 5,000 values held 5,000 copies of the key at
    once, about 100 MB for a 35 KB paste. Each value now waits with a link to
    where it was reached, and only a refusal spells its location out.

    Measured from what is traced when the import starts, so it holds where the
    whole run is traced too (``PYTHONTRACEMALLOC``).
    """
    text = json.dumps({"mcpServers": {"docs": _URL}, "k" * 20_000: [0] * 5_000})
    traced = tracemalloc.is_tracing()
    if not traced:
        tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        before, _ = tracemalloc.get_traced_memory()
        result = config_import.parse_import(text)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        if not traced:
            tracemalloc.stop()

    assert [draft.label for draft in result.drafts] == ["docs"]
    assert peak - before < 8 * 1024 * 1024


def test_a_character_beyond_the_basic_plane_is_imported() -> None:
    """JSON escapes it as a surrogate pair, which decodes to one whole character."""
    store = FakeStore()
    client = _client(store)
    text = json.dumps({"mcpServers": {"docs \U0001f4da": _URL}})
    assert "\\ud83d\\udcda" in text

    preview = _post(client, {"text": text})
    saved = _post(client, {"text": text, "save": True})

    assert preview.status_code == 200
    assert [draft["label"] for draft in preview.json()["drafts"]] == ["docs \U0001f4da"]
    assert saved.status_code == 200
    assert [row["label"] for row in store.connections.values()] == ["docs \U0001f4da"]


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"env_secrets": {"API_KEY": "abcd\x00efghij"}}, id="env-secret"),
        pytest.param(
            {"server_secrets": {"wiki": {"API\ud800KEY": "abcdefghij"}}}, id="server-secret"
        ),
        pytest.param({"locations": {"wiki": "sand\x00box"}}, id="location"),
    ],
)
def test_a_request_field_is_left_to_the_check_every_body_gets(fields: dict[str, Any]) -> None:
    """What the request carries outside the pasted text is refused before the import reads it."""
    store = FakeStore()
    text = json.dumps({"mcpServers": {"wiki": {**_PACKAGE, "env": {"API_KEY": "${API_KEY}"}}}})

    response = _post(_client(store), {"text": text, "save": True, **fields})

    assert response.status_code == 422
    assert store.connections == {}
