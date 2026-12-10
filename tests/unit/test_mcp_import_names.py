"""An imported server is named as one added by hand: its name, trimmed.

A server added by hand is saved with its label trimmed, and one with only
spaces for a name shows as "MCP server". A pasted configuration kept the
spaces around a server's name, so one named with spaces alone was saved as a
blank card. The preview shows the trimmed name, and the save, which is given
each server's location and missing values by the name the preview showed,
gives them to it. A name longer than a label may be, which adding or editing a
server by hand refuses, is not imported either.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore, _client

from cloud_agent.mcp.models import MAX_LABEL_CHARS
from cloud_agent.mcp.registry import mcp_cipher

_ADD = "/v1/agent/mcp/connections"
_IMPORT = "/v1/agent/mcp/connections/import"


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the deployment a key, so a typed-in value can be sealed at all."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


def _paste(servers: dict[str, Any]) -> str:
    return json.dumps({"mcpServers": servers})


@pytest.mark.parametrize(
    ("name", "label", "shown"),
    [("  Docs  ", "Docs", "Docs"), ("   ", "", "MCP server")],
    ids=["padded", "spaces-only"],
)
def test_an_imported_server_is_named_as_one_added_by_hand(
    name: str, label: str, shown: str
) -> None:
    store = FakeStore()
    text = _paste({name: {"url": "https://imported.example.com/mcp"}})
    with _client(store) as client:
        added = client.post(_ADD, json={"label": name, "url": "https://added.example.com/mcp"})
        preview = client.post(_IMPORT, json={"text": text})
        imported = client.post(_IMPORT, json={"text": text, "save": True})

    assert added.status_code == 201, added.text
    assert preview.status_code == 200, preview.text
    assert [draft["label"] for draft in preview.json()["drafts"]] == [label]
    assert imported.status_code == 200, imported.text
    assert [row["label"] for row in store.connections.values()] == [label, label]
    assert added.json()["label"] == shown
    assert [view["label"] for view in imported.json()["saved"]] == [shown]


def test_a_name_too_long_to_add_by_hand_is_not_imported() -> None:
    """Adding or editing a server refuses a label over the limit; the import does too.

    The entry is listed with the others that cannot be imported, with the
    reason, in the preview as at the save, and the rest of the paste is added.
    """
    name = "n" * (MAX_LABEL_CHARS + 1)
    text = _paste(
        {
            name: {"url": "https://long.example.com/mcp"},
            "docs": {"url": "https://docs.example.com/mcp"},
        }
    )
    store = FakeStore()
    with _client(store) as client:
        added = client.post(_ADD, json={"label": name, "url": "https://added.example.com/mcp"})
        docs = client.post(_ADD, json={"label": "docs", "url": "https://added.example.com/mcp"})
        edited = client.patch(
            f"{_ADD}/{docs.json()['id']}", json={"expected_config_revision": 1, "label": name}
        )
        preview = client.post(_IMPORT, json={"text": text})
        imported = client.post(_IMPORT, json={"text": text, "save": True})

    too_long = f"String should have at most {MAX_LABEL_CHARS} characters"
    assert (added.status_code, added.json()["detail"][0]["msg"]) == (422, too_long)
    assert (edited.status_code, edited.json()["detail"][0]["msg"]) == (422, too_long)
    rejected = [
        {"name": name, "reason": f"the name should have at most {MAX_LABEL_CHARS} characters"}
    ]
    assert preview.status_code == 200, preview.text
    assert [draft["label"] for draft in preview.json()["drafts"]] == ["docs"]
    assert preview.json()["rejected"] == rejected
    assert imported.status_code == 200, imported.text
    assert [view["label"] for view in imported.json()["saved"]] == ["docs"]
    assert imported.json()["rejected"] == rejected
    assert [row["label"] for row in store.connections.values()] == ["docs", "docs"]


def test_a_value_given_for_the_name_the_preview_showed_reaches_its_server() -> None:
    text = _paste(
        {
            "  wiki  ": {
                "command": "npx",
                "args": ["-y", "@scope/wiki-mcp@1.0.0"],
                "env": {"API_KEY": "${env:API_KEY}"},
            }
        }
    )
    store = FakeStore()
    with _client(store) as client:
        preview = client.post(_IMPORT, json={"text": text})
        [draft] = preview.json()["drafts"]
        saved = client.post(
            _IMPORT,
            json={
                "text": text,
                "save": True,
                "locations": {draft["label"]: draft["location"]},
                "server_secrets": {draft["label"]: {"API_KEY": "abcdefgh12"}},
            },
        )

    assert draft["label"] == "wiki"
    assert saved.status_code == 200, saved.text
    (row,) = store.connections.values()
    assert row["label"] == "wiki"
    sealed = row["launch_spec"]["env_secrets"]["API_KEY"]
    assert mcp_cipher(_ENCRYPTION_KEY).decrypt(sealed) == "abcdefgh12"
