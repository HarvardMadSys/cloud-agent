"""A paste that neither JSON nor TOML reads is refused in a sentence for people.

The import used to join Python's ``json`` and ``tomllib`` exception strings,
so the person who pasted a broken configuration read "that is neither a JSON
nor a TOML MCP configuration (json: Expecting value: line 1 column 29 (char 28);
toml: Invalid statement (at line 1, column 1))" (#1682). It now names the
format the paste is evidently meant in and where reading it stopped.
"""

from __future__ import annotations

import pytest

from cloud_agent.mcp import config_import


def _refusal(text: str, format_hint: str | None = None) -> str:
    with pytest.raises(config_import.ImportError_) as refused:
        config_import.parse_import(text, format_hint=format_hint)
    return str(refused.value)


def test_broken_json_is_reported_as_json_with_where_it_stops() -> None:
    assert _refusal('{ "mcpServers": { "broken": ') == (
        "This is not valid JSON. It stops at line 1, column 29: Expecting value."
    )


def test_a_byte_order_mark_before_the_paste_is_not_part_of_it() -> None:
    assert _refusal('\ufeff{"mcpServers": {') == (
        "This is not valid JSON. It stops at line 1, column 17: "
        "Expecting property name enclosed in double quotes."
    )
    read = config_import.parse_import(
        '\ufeff{"mcpServers": {"docs": {"url": "https://docs.example.com/mcp"}}}'
    )
    assert [draft.label for draft in read.drafts] == ["docs"]


def test_a_paste_that_is_not_json_is_reported_as_toml() -> None:
    assert _refusal("mcpServers = 3 = 4") == (
        "This is not valid JSON or TOML. Read as TOML, it stops at line 1, column 16: "
        "Expected newline or end of document after a statement."
    )


def test_toml_that_ends_too_soon_says_so() -> None:
    assert _refusal('[mcp_servers.docs]\nurl = "https://docs.example.com/mcp"\nargs = [1,') == (
        "This is not valid JSON or TOML. Read as TOML, it stops at the end: Invalid value."
    )


@pytest.mark.parametrize(
    ("text", "hint", "expected"),
    [
        ("{bad", "json", "This is not valid JSON. It stops at line 1, column 2: "),
        ("[x", "toml", "This is not valid TOML. It stops at the end: "),
    ],
    ids=["json", "toml"],
)
def test_a_hinted_format_is_the_one_reported(text: str, hint: str, expected: str) -> None:
    assert _refusal(text, hint).startswith(expected)


@pytest.mark.parametrize(
    "text",
    ['{ "mcpServers": { "broken": ', "mcpServers = 3 = 4", "x", "[x"],
)
def test_the_refusal_is_a_sentence_without_parser_internals(text: str) -> None:
    message = _refusal(text)
    assert message[0].isupper()
    assert message.endswith(".")
    assert "(char " not in message
    assert "json:" not in message and "toml:" not in message
