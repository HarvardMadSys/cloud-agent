"""Registry text Postgres refuses never reaches the saved directory or an offered configuration.

Postgres takes neither U+0000 nor a surrogate code point: jsonb refuses their
escapes and a text column refuses both characters. A Registry sends them as the
ASCII escapes "\\u0000" and "\\ud800", which json.loads decodes into the
string. The directory is saved as one jsonb document, so one such string failed
every sync while its record stayed listed. And importing a configuration stores
its address and environment in the connection row.

A record's display text (its title, description and version) is kept with each
such character replaced by U+FFFD. Its name is its identity, so a name holding
one drops the record. A link, header value or environment value holding one is
refused like any other value the directory cannot use.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest

from cloud_agent.mcp import catalog
from cloud_agent.mcp.catalog import fetch_catalog

_OFFICIAL = "io.modelcontextprotocol.registry/official"
_REFUSED = {"nul": "\x00", "lone-surrogate": "\ud800"}
_REMOTE = {"type": "streamable-http", "url": "https://docs.example.com/mcp"}
_REMOTE_LABEL = "https://docs.example.com/mcp (streamable-http)"
_PACKAGE_LABEL = "npm · pkg@1.0.0"
_PACKAGE = {
    "registryType": "npm",
    "identifier": "pkg",
    "version": "1.0.0",
    "transport": {"type": "stdio"},
}
_REPLACED = "bad \ufffd text"


def _record(name: str, **server: Any) -> dict[str, Any]:
    return {
        "server": {
            "name": name,
            "title": "Docs",
            "description": "Team knowledge",
            "version": "1.2.3",
            **server,
        },
        "_meta": {_OFFICIAL: {"status": "active", "isLatest": True}},
    }


def _page(*records: dict[str, Any]) -> bytes:
    """One Registry page as a Registry sends it: JSON with ASCII escapes."""
    return json.dumps({"servers": list(records), "metadata": {}}).encode()


async def _sync(body: bytes) -> list[dict[str, Any]]:
    """The entries a complete sync of that one page saves."""
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    async with httpx.AsyncClient(transport=transport) as client:
        return list(await fetch_catalog(client))


async def _one(**server: Any) -> dict[str, Any]:
    """The entry a sync saves for one record holding ``server``'s fields."""
    entries = await _sync(_page(_record("com.example/docs", **server)))
    assert [entry["name"] for entry in entries] == ["com.example/docs"]
    assert _storable(entries)
    return entries[0]


def _storable(value: Any) -> bool:
    """What Postgres takes: no string, key or value, holds U+0000 or a surrogate."""
    if isinstance(value, str):
        try:
            value.encode()  # UTF-8 has no form for a surrogate code point
        except UnicodeEncodeError:
            return False
        return "\x00" not in value
    if isinstance(value, dict):
        return all(_storable(key) and _storable(item) for key, item in value.items())
    if isinstance(value, list):
        return all(_storable(item) for item in value)
    return True


@pytest.mark.parametrize("character", _REFUSED.values(), ids=_REFUSED)
async def test_a_name_holding_refused_text_drops_its_record_and_keeps_the_others(character):
    body = _page(
        _record("com.example/first"),
        _record(f"com.example/bad-{character}-name"),
        _record("com.example/second"),
    )
    assert b"\\u0000" in body or b"\\ud800" in body

    entries = await _sync(body)

    assert [entry["name"] for entry in entries] == ["com.example/first", "com.example/second"]
    assert _storable(entries)


@pytest.mark.parametrize("character", _REFUSED.values(), ids=_REFUSED)
@pytest.mark.parametrize(
    ("field", "key"), [("title", "label"), ("description", "description"), ("version", "version")]
)
async def test_display_text_keeps_its_record_with_refused_text_replaced(field, key, character):
    entry = await _one(remotes=[_REMOTE], **{field: f"bad {character} text"})

    assert entry[key] == _REPLACED
    # The label also names the server in each configuration's document.
    documents = [json.loads(item["json"]) for item in entry["configurations"]]
    assert [list(document["mcpServers"]) for document in documents] == [[entry["label"]]]


async def test_only_text_the_entry_keeps_is_replaced():
    """Refused text past a field's limit, or in a field the entry ignores, is never saved."""
    entry = await _one(
        title="t" * 200 + "\x00",
        description="d" * 2000 + "\x00",
        version="1" * 100 + "\ud800",
        unknownField="\x00",
    )

    assert (entry["label"], entry["description"], entry["version"]) == (
        "t" * 200,
        "d" * 2000,
        "1" * 100,
    )


_LINKS = {
    # The repository's link stands in for a refused website.
    "website": lambda bad: (
        {"websiteUrl": bad, "repository": {"url": "https://github.com/example/docs"}},
        ("website_url", "https://github.com/example/docs"),
    ),
    "repository": lambda bad: ({"repository": {"url": bad}}, ("website_url", None)),
    # The next icon that can be stored is chosen.
    "icon": lambda bad: (
        {
            "icons": [
                {"src": bad, "mimeType": "image/png"},
                {"src": "https://docs.example.com/icon.png", "mimeType": "image/png"},
            ]
        },
        ("icon_url", "https://docs.example.com/icon.png"),
    ),
}


@pytest.mark.parametrize("character", _REFUSED.values(), ids=_REFUSED)
@pytest.mark.parametrize("link", _LINKS)
async def test_a_link_holding_refused_text_is_left_out_and_the_record_kept(link, character):
    server, (key, expected) = _LINKS[link](f"https://docs.example.com/a{character}b")

    entry = await _one(**server)

    assert entry[key] == expected


_ENVIRONMENTS = {
    # An optional variable is left out, as one with no usable value is.
    "optional": lambda bad: (
        [{"name": "MODE", "value": f"a{bad}b"}, {"name": "REGION", "value": "eu"}],
        {"REGION": "eu"},
    ),
    # A required secret is asked for, as one with no usable value is.
    "required-secret": lambda bad: (
        [{"name": "API_KEY", "isRequired": True, "isSecret": True, "value": f"k{bad}v"}],
        {"API_KEY": "${env:API_KEY}"},
    ),
}


@pytest.mark.parametrize("character", _REFUSED.values(), ids=_REFUSED)
@pytest.mark.parametrize("variable", _ENVIRONMENTS)
async def test_an_environment_value_holding_refused_text_is_not_prefilled(variable, character):
    variables, env = _ENVIRONMENTS[variable](character)

    entry = await _one(packages=[{**_PACKAGE, "environmentVariables": variables}])

    assert [item["label"] for item in entry["configurations"]] == [_PACKAGE_LABEL]
    document = json.loads(entry["configurations"][0]["json"])
    assert document["mcpServers"]["Docs"]["env"] == env


_CONFIGURATIONS = {
    # Its address reaches the configuration's label and document.
    "remote-url": lambda bad: {
        "remotes": [_REMOTE, {**_REMOTE, "url": f"https://x.example/{bad}"}]
    },
    # A remote needing a header it cannot prefill offers nothing.
    "required-header-value": lambda bad: {
        "remotes": [
            _REMOTE,
            {
                **_REMOTE,
                "url": "https://docs.example.com/private",
                "headers": [{"name": "X-Api-Key", "isRequired": True, "value": f"k{bad}v"}],
            },
        ]
    },
    # An optional header it cannot prefill offers no configuration of its own.
    "optional-header-value": lambda bad: {
        "remotes": [{**_REMOTE, "headers": [{"name": "X-Api-Key", "value": f"k{bad}v"}]}]
    },
    # A required plain variable stays in the launch spec an import stores.
    "required-environment-value": lambda bad: {
        "packages": [
            _PACKAGE,
            {
                **_PACKAGE,
                "identifier": "other",
                "environmentVariables": [{"name": "MODE", "isRequired": True, "value": f"a{bad}b"}],
            },
        ]
    },
    # The package's identifier and version make the configuration's label.
    "package-identifier": lambda bad: {
        "packages": [_PACKAGE, {**_PACKAGE, "identifier": f"p{bad}"}]
    },
    "package-version": lambda bad: {
        "packages": [_PACKAGE, {**_PACKAGE, "identifier": "other", "version": f"1.0.{bad}"}]
    },
}


@pytest.mark.parametrize("character", _REFUSED.values(), ids=_REFUSED)
@pytest.mark.parametrize("where", _CONFIGURATIONS)
async def test_a_configuration_carrying_refused_text_is_not_offered(where, character):
    """The record stays listed with its other configuration, and none offered carries such text."""
    server = _CONFIGURATIONS[where](character)
    clean = _REMOTE_LABEL if "remotes" in server else _PACKAGE_LABEL

    entry = await _one(**server)

    configurations = entry["configurations"]
    assert [configuration["label"] for configuration in configurations] == [clean]
    assert all(_storable(json.loads(item["json"])) for item in configurations)


async def test_an_astral_character_sent_as_a_surrogate_pair_is_kept():
    rocket = "\U0001f680"
    body = _page(
        _record(
            f"com.example/{rocket}",
            title=f"Launch {rocket}",
            description=f"{rocket} rockets",
            version=f"1.0.0-{rocket}",
            remotes=[{**_REMOTE, "url": f"https://docs.example.com/{rocket}"}],
        )
    )
    assert b'"Launch \\ud83d\\ude80"' in body  # a valid pair, escaped as a Registry sends it

    entries = await _sync(body)

    assert [
        (entry["name"], entry["label"], entry["description"], entry["version"]) for entry in entries
    ] == [(f"com.example/{rocket}", f"Launch {rocket}", f"{rocket} rockets", f"1.0.0-{rocket}")]
    assert [item["label"] for item in entries[0]["configurations"]] == [
        f"https://docs.example.com/{rocket} (streamable-http)"
    ]
    assert _storable(entries)


# The catalog refuses this text in layers, and a layer behind each check gives the
# same result, so the tests above pass with any one of the four checks below
# removed: _config's backstop, catalog_entry's backstop, the name check and
# _header_value's NUL check. Each test below opens a gap on purpose so that the
# check it names is the only one left to refuse. Only a gap in a validator reaches
# a backstop, so the backstops also warn: once per record, however many
# configurations they leave out.


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == catalog.__name__ and record.levelno >= logging.WARNING
    ]


async def test_the_configuration_backstop_leaves_out_what_a_validator_let_through(
    monkeypatch, caplog
):
    """With the address check letting anything through, the record keeps its other remote."""
    monkeypatch.setattr(catalog, "_https", lambda value: value)

    entry = await _one(
        remotes=[
            _REMOTE,
            {**_REMOTE, "url": "https://docs.example.com/a\x00b"},
            {**_REMOTE, "url": "https://docs.example.com/c\x00d"},
        ]
    )

    assert [item["label"] for item in entry["configurations"]] == [_REMOTE_LABEL]
    assert _warnings(caplog) == [
        "MCP directory left out 2 configuration(s) of 'com.example/docs': a validator let "
        "through text Postgres refuses"
    ]


async def test_the_configuration_backstop_leaves_out_a_package_a_validator_let_through(
    monkeypatch, caplog
):
    """With the environment check letting a NUL through, the record keeps its remote."""
    monkeypatch.setattr(catalog, "_package_environment", lambda variables: {"MODE": "a\x00b"})

    entry = await _one(remotes=[_REMOTE], packages=[_PACKAGE])

    assert [item["label"] for item in entry["configurations"]] == [_REMOTE_LABEL]
    assert _warnings(caplog) == [
        "MCP directory left out 1 configuration(s) of 'com.example/docs': a validator let "
        "through text Postgres refuses"
    ]


async def test_the_entry_backstop_drops_a_record_a_replacement_missed(monkeypatch, caplog):
    """With display text left as it came, the record is dropped and the others still save."""
    monkeypatch.setattr(catalog, "storable_text", lambda value: value)

    entries = await _sync(
        _page(
            _record("com.example/first"),
            # The label names the server in each configuration's document, so
            # _config's backstop refuses all three as well.
            _record(
                "com.example/docs",
                title="bad \x00 text",
                remotes=[_REMOTE, {**_REMOTE, "url": "https://docs.example.com/other"}],
                packages=[_PACKAGE],
            ),
            _record("com.example/second"),
        )
    )

    assert [entry["name"] for entry in entries] == ["com.example/first", "com.example/second"]
    assert _storable(entries)
    assert _warnings(caplog) == [
        "MCP directory left out 'com.example/docs': a validator let through text Postgres refuses"
    ]


async def test_a_name_holding_refused_text_is_refused_by_its_own_check(monkeypatch):
    """With both backstops passing every object, the name's own check still drops the record."""
    check = catalog.is_storable_json
    monkeypatch.setattr(
        catalog, "is_storable_json", lambda value: isinstance(value, dict) or check(value)
    )

    entries = await _sync(
        _page(
            _record("com.example/first"),
            _record("com.example/bad-\x00-name"),
            _record("com.example/second"),
        )
    )

    assert [entry["name"] for entry in entries] == ["com.example/first", "com.example/second"]


async def test_a_header_value_holding_nul_is_refused_by_its_own_check(monkeypatch):
    """With both backstops passing everything, a remote requiring that header offers nothing."""
    monkeypatch.setattr(catalog, "is_storable_json", lambda value: True)
    header = {"name": "X-Api-Key", "isRequired": True, "value": "k\x00v"}

    entry = await _one(
        remotes=[
            _REMOTE,
            {**_REMOTE, "url": "https://docs.example.com/private", "headers": [header]},
        ]
    )

    assert [item["label"] for item in entry["configurations"]] == [_REMOTE_LABEL]


async def test_what_a_check_refuses_by_design_is_not_warned_about(caplog):
    """Only a backstop warns: any other refusal is a check doing its job."""
    bad = "https://docs.example.com/a\x00b"
    header = {"name": "X-Api-Key", "isRequired": True, "value": "k\x00v"}
    variable = {"name": "MODE", "isRequired": True, "value": "a\x00b"}

    entries = await _sync(
        _page(
            _record("com.example/bad-\x00-name"),
            _record("com.example/title", title="bad \x00 text"),
            _record("com.example/link", websiteUrl=bad),
            _record("com.example/address", remotes=[{**_REMOTE, "url": bad}]),
            _record("com.example/header", remotes=[{**_REMOTE, "headers": [header]}]),
            _record(
                "com.example/variable",
                packages=[{**_PACKAGE, "environmentVariables": [variable]}],
            ),
        )
    )

    assert sorted(entry["name"] for entry in entries) == [
        "com.example/address",
        "com.example/header",
        "com.example/link",
        "com.example/title",
        "com.example/variable",
    ]
    assert _storable(entries)
    assert _warnings(caplog) == []
