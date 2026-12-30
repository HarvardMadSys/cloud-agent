"""What a pasted program's values become: a sealed key, a plain setting or the workspace."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.test_cloud_agent_mcp import gateway
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore, _client

from cloud_agent.mcp.config_import import ImportDraft, parse_import
from cloud_agent.mcp.launch import LaunchPlanError, check_launch
from cloud_agent.mcp.models import HeaderAuth, LaunchSpec
from cloud_agent.mcp.registry import mcp_cipher

_IMPORT = "/v1/agent/mcp/connections/import"


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


def _paste(*args: Any, **env: Any) -> str:
    entry = {"command": "npx", "args": ["pkg@1.2.3", *args], "env": env}
    return json.dumps({"mcpServers": {"tasks": entry}})


def _draft(*args: Any, **env: Any) -> ImportDraft:
    (draft,) = parse_import(_paste(*args, **env)).drafts
    return draft


def _started(draft: ImportDraft, chat: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    """What the gateway starts for an imported program, after the control plane's check."""
    assert draft.launch is not None
    check_launch(draft.launch)
    spec = gateway.ServerSpec(
        "tasks", draft.launch.command, draft.launch.args, tuple(sorted(draft.launch.env.items()))
    )
    keys = {secret.name: secret.value for secret in draft.secrets if secret.value}
    argv, env = gateway.server_argv_env(spec, "/home/x", {**chat, **keys})
    return argv[2:], env


def _save(text: str, **typed: str) -> Any:
    store = FakeStore()
    body = {"text": text, "save": True, "server_secrets": {"tasks": typed}}
    with _client(store) as client:
        response = client.post(_IMPORT, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["rejected"] == []
    (row,) = store.connections.values()
    return row["launch_spec"]


#: Put together here, so that no scanner takes the file for one that holds a credential.
_LONG = "placeholder-" * 2
_BEARER = f"Bearer {_LONG}"


@pytest.mark.parametrize("name", ["AUTH_HEADER", "AUTH_TOKEN", "GREETING"])
def test_mcp_remote_is_left_to_fill_a_key_in_its_header(name: str) -> None:
    """As it documents: ``--header Authorization:${AUTH_HEADER}``, filled from its environment."""
    header = f"Authorization:${{{name}}}"
    entry = {
        "command": "npx",
        "args": ["mcp-remote@1.2.3", "https://a.example/mcp", "--header", header],
        "env": {name: _BEARER},
    }
    (draft,) = parse_import(json.dumps({"mcpServers": {"tasks": entry}})).drafts
    args, env = _started(draft, {})
    assert args == ["https://a.example/mcp", "--header", header]
    assert env[name] == _BEARER
    assert draft.warnings == ()


@pytest.mark.parametrize(
    "args",
    [
        ("pkg@1.2.3", "--header", "Authorization:${API_KEY}"),
        ("pkg@1.2.3", "--api-key=${API_KEY}"),
        ("mcp-remote@1.2.3", "https://a.example/mcp?key=${API_KEY}"),
        ("mcp-remote@1.2.3", "--header", "X:${OTHER}"),
        ("mcp-remote-other@1.2.3", "--header", "X:${API_KEY}"),
    ],
)
def test_a_key_anywhere_else_in_an_argument_is_refused_in_the_form_too(args: Any) -> None:
    """Such a server would be given the reference as its text."""
    env = {"API_KEY": "secret://API_KEY", "FROM": "secret://OTHER"}
    launch = {"command": "npx", "args": list(args), "env": env}
    body = {
        "label": "tasks",
        "transport": "stdio",
        "location": "sandbox",
        "launch": launch,
        "env_secrets": {"API_KEY": _LONG, "OTHER": _LONG},
    }
    with pytest.raises(LaunchPlanError, match="never in an argument"):
        check_launch(LaunchSpec(command="npx", args=args, env=env))
    with _client(FakeStore()) as client:
        response = client.post("/v1/agent/mcp/connections", json=body)
    assert response.status_code == 400, response.text
    assert "never in an argument" in response.text


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DATABASE_URL", f"postgresql://app:{_LONG}@db.example.com/app"),
        ("API_KEY", _LONG),
        ("API_KEY", "${env:API_KEY}"),
    ],
)
def test_a_server_with_a_key_in_an_argument_does_not_stop_the_others(name: str, value: str) -> None:
    """The preview says it already, and what to do, and the save takes the servers around it."""
    good = {"command": "npx", "args": ["pkg@1.2.3"]}
    bad = {**good, "args": ["pkg@1.2.3", f"${{{name}}}"], "env": {name: value}}
    text = json.dumps({"mcpServers": {"first": good, "bad": bad, "last": good}})
    for save in (False, True):
        store = FakeStore()
        with _client(store) as client:
            response = client.post(_IMPORT, json={"text": text, "save": save})
        assert response.status_code == 200, response.text
        answer = response.json()
        assert [draft["label"] for draft in answer["drafts"]] == ["first", "last"]
        (rejected,) = answer["rejected"]
        assert rejected["name"] == "bad"
        assert f"take ${{{name}}} out of args" in rejected["reason"]
        assert _LONG not in response.text
        saved = [row["label"] for row in store.connections.values()]
        assert saved == (["first", "last"] if save else [])


def test_an_argument_takes_a_plain_value_of_the_servers_own_environment() -> None:
    draft = _draft("--site", "${env:SITE}", "--team=${TEAM}", SITE="https://a.example")
    args, _env = _started(draft, {"SITE": "https://chat.example", "TEAM": "red"})
    assert args == ["--site", "https://a.example", "--team=red"]
    assert draft.warnings == ()


def test_an_argument_takes_the_chats_value_for_an_empty_one() -> None:
    draft = _draft("${env:ROOT}", ROOT="")
    args, _env = _started(draft, {"ROOT": "/workspace/app"})
    assert args == ["/workspace/app"]
    assert draft.warnings == ("ROOT is read from the chat's environment; set it there",)


@pytest.mark.parametrize("value", ["", "your-region", "${CHAT}"])
def test_a_server_saved_earlier_is_read_as_it_was(value: str) -> None:
    """Its arguments have only the chat's values, whatever its ``env`` sets."""
    spec = gateway.ServerSpec("tasks", "npx", ("pkg@1.2.3", "${REGION}"), (("REGION", value),))
    argv, _env = gateway.server_argv_env(spec, "/home/x", {"REGION": "eu", "CHAT": "c"})
    assert argv[2:] == ["eu"]


@pytest.mark.parametrize("name", ["API_KEY", "AUTHORIZATION"])
@pytest.mark.parametrize("value", ["", "  ", None, "Bearer ", "bearer"])
def test_a_key_left_out_of_a_paste_is_asked_for(name: str, value: Any) -> None:
    (secret,) = _draft(**{name: value}).secrets
    assert (secret.name, secret.value) == (name, None)
    launch = _save(_paste(**{name: value}), **{name: _BEARER})
    assert mcp_cipher().decrypt(launch["env_secrets"][name]) == _BEARER


@pytest.mark.parametrize(
    ("name", "value", "scheme"),
    [
        ("Authorization", "", ""),
        ("Authorization", None, ""),
        ("Authorization", "Bearer ", "Bearer"),
        ("Authorization", "Bearer", "Bearer"),
        ("X-Api-Key", " ", ""),
    ],
)
def test_a_key_left_out_of_a_header_is_asked_for(name: str, value: Any, scheme: str) -> None:
    """After a scheme alone only the token is asked for, as after ``Bearer ${TOKEN}``."""
    entry = {"url": "https://a.example/mcp", "headers": {name: value}}
    (draft,) = parse_import(json.dumps({"mcpServers": {"docs": entry}})).drafts
    assert [(secret.name, secret.value) for secret in draft.secrets] == [(name, None)]
    assert draft.header_auth == HeaderAuth(header_name=name, scheme=scheme)
    assert draft.warnings == ()


@pytest.mark.parametrize("name", ["KEYCLOAK_URL", "KEYBOARD_LAYOUT", "MONKEY", "MAX_TOKENS"])
@pytest.mark.parametrize("value", ["", None])
def test_a_setting_that_only_sounds_like_a_key_may_be_left_empty(name: str, value: Any) -> None:
    assert [
        secret.value for secret in _draft(**{name: value}).secrets if secret.value is None
    ] == []


def test_a_header_from_no_variable_is_asked_for() -> None:
    entry = {"url": "https://a.example/mcp", "env_http_headers": {"X-Api-Key": None}}
    (draft,) = parse_import(json.dumps({"mcp_servers": {"docs": entry}})).drafts
    assert [(secret.name, secret.value) for secret in draft.secrets] == [("X-Api-Key", None)]


def test_a_scheme_that_is_not_kept_is_asked_for_with_the_key() -> None:
    assert _draft(AUTHORIZATION="Bearer ").warnings == (
        "AUTHORIZATION has only 'Bearer'; "
        "enter the whole value of AUTHORIZATION, not only what follows",
    )


def test_null_and_booleans_are_written_as_json_writes_them() -> None:
    draft = _draft("--debug", True, ROOT=None, DEBUG=True, CACHE=False)
    assert draft.launch is not None
    assert draft.launch.args == ("pkg@1.2.3", "--debug", "true")
    assert draft.launch.env == {"ROOT": "", "DEBUG": "true", "CACHE": "false"}


@pytest.mark.parametrize("value", [{"a": 1}, [], ["a"]])
@pytest.mark.parametrize("where", ["env", "headers"])
def test_an_object_or_a_list_for_a_value_is_refused(where: str, value: Any) -> None:
    target = {"command": "npx"} if where == "env" else {"url": "https://a.example/mcp"}
    good = {"command": "npx", "args": ["pkg@1.2.3"]}
    servers = {"good": good, "bad": {**target, where: {"API_KEY": value}}}
    result = parse_import(json.dumps({"mcpServers": servers}))
    assert [draft.label for draft in result.drafts] == ["good"]
    reason = f"a value in {where} is an object or a list; write it as text, in quotation marks"
    assert result.rejected == (("bad", reason),)


def _kept(name: str, value: Any) -> str:
    """How an import of one ``env`` entry ends: sealed, plain or refused."""
    text = _paste(**{name: value})
    with _client(FakeStore()) as client:
        response = client.post(_IMPORT, json={"text": text})
    if response.json()["rejected"]:
        (rejected,) = response.json()["rejected"]
        assert "must contain at least 8 characters" in rejected["reason"]
        return "refused"
    (draft,) = parse_import(text).drafts
    return "sealed" if draft.secrets else "plain"


@pytest.mark.parametrize(
    ("name", "value", "before", "now"),
    [
        # A key's name, whatever stands around the word.
        *(
            (name, value, outcome, outcome)
            for name in (
                *(
                    "API_KEY",
                    "apiKey",
                    "APIKEY",
                    "API_KEY_VALUE",
                    "KEY_2",
                    "KEY_PREFIX",
                    "API_KEYS",
                ),
                *("PASSWORD_PROD", "DB_PASSWORD_DEV", "SECRET_STAGING", "TOKEN_V2", "apiKeyProd"),
                *("PASSWORDS", "MAX_SECRET", "USER_CREDENTIALS_FILE", "KEYCLOAK_CLIENT_SECRET"),
            )
            for value, outcome in (("abc12", "refused"), ("1234567", "refused"), (_LONG, "sealed"))
            if (name, value) != ("MAX_SECRET", "1234567")
        ),
        # A setting that only has such a word in its name.
        ("MAX_TOKENS", 64000, "refused", "plain"),
        ("tokenLimit", "4096", "refused", "plain"),
        ("TOKENS_PER_MINUTE", "90k", "refused", "plain"),
        ("MAX_TOKENS", "abc", "refused", "refused"),
        ("REQUIRE_AUTH_TOKEN", True, "refused", "plain"),
        ("USE_API_KEY", "0", "refused", "plain"),
        ("PASSWORD", "1", "refused", "refused"),
        ("KEYCLOAK_REALM", "main", "refused", "plain"),
        ("KEYBOARD", "us", "refused", "plain"),
        # Names that may be a key's: a value that can be sealed is, and none is refused.
        ("X_AUTH", _LONG, "plain", "sealed"),
        ("AUTH_HEADER", _LONG, "plain", "sealed"),
        ("DB_PASS", _LONG, "plain", "sealed"),
        ("DB_PWD", _LONG, "plain", "sealed"),
        ("SSH_PASSPHRASE", _LONG, "plain", "sealed"),
        ("MCP_AUTH", "oauth", "plain", "plain"),
        ("X_AUTH", "none", "plain", "plain"),
        ("PWD", "/tmp", "plain", "plain"),
        ("PROJECT_PWD", "/home/me/project", "plain", "plain"),
        ("PROJECT_PWD", "C:\\Users\\me", "plain", "plain"),
        ("PWD", "/workspace/some/folder", "plain", "plain"),
        # A value that carries a credential, under any name.
        ("GREETING", _BEARER, "plain", "sealed"),
        ("EXTRA", f"authorization: basic {_LONG}", "plain", "sealed"),
        ("OPENAPI_MCP_HEADERS", json.dumps({"Authorization": _BEARER}), "plain", "sealed"),
        ("OPENAPI_MCP_HEADERS", json.dumps({"X-Api-Key": _LONG}), "plain", "sealed"),
        ("OTLP_HEADERS", f"Authorization=Bearer%20{_LONG}", "plain", "sealed"),
        ("DATABASE_URL", f"postgresql://app:{_LONG}@db.example.com/app", "plain", "sealed"),
        ("UPSTREAMS", f"https://a.example, https://:{_LONG}@example.com/", "plain", "sealed"),
        # And one that carries none.
        ("AUTH_URL", "https://auth.example.com/login", "plain", "plain"),
        ("SITE", "https://example.com/a:b@c", "plain", "plain"),
        ("PROXY", "http://user@example.com:8080", "plain", "plain"),
        ("TITLE", "Basic of the day", "plain", "plain"),
        ("PROMPT", "Use basic authentication for the site", "plain", "plain"),
        ("EXTRA", "use basic dXNlcjpwYXNz here", "plain", "sealed"),
        ("AUTHOR", "Bearer", "plain", "plain"),
        ("PASS_THROUGH_HEADERS", "accept,user-agent", "plain", "plain"),
        ("ROOT", "", "plain", "plain"),
    ],
)
def test_what_an_import_keeps_of_a_value(name: str, value: Any, before: str, now: str) -> None:
    """``before`` is what an import did until it told settings from keys.

    None that was sealed or refused as a key may become readable but for a setting, and none that
    was saved may be refused.
    """
    assert _kept(name, value) == now
    assert (before, now) in {
        ("refused", "plain"),
        ("plain", "sealed"),
        ("refused", "refused"),
        ("sealed", "sealed"),
        ("plain", "plain"),
    }


def test_a_setting_is_named_when_it_is_kept_and_a_sealed_value_can_be_opened() -> None:
    text = _paste(MAX_TOKENS=64000, API_KEY=_LONG)
    (draft,) = parse_import(text).drafts
    assert draft.warnings == ("MAX_TOKENS is stored as a plain setting, not as a key",)
    launch = _save(text)
    assert launch["env"] == {"MAX_TOKENS": "64000", "API_KEY": "secret://API_KEY"}
    assert list(launch["env_secrets"]) == ["API_KEY"]
    assert mcp_cipher().decrypt(launch["env_secrets"]["API_KEY"]) == _LONG


def test_a_short_setting_typed_in_for_a_paste_is_saved_plain() -> None:
    text = _paste(LOG_LEVEL="${env:LOG_LEVEL}", API_KEY="${env:API_KEY}")
    launch = _save(text, LOG_LEVEL="debug", API_KEY=_LONG)
    assert launch["env"] == {"LOG_LEVEL": "debug", "API_KEY": "secret://API_KEY"}
    assert list(launch["env_secrets"]) == ["API_KEY"]
    assert _save(_paste(MODE="${env:MODE}"), MODE="fast")["env"] == {"MODE": "fast"}


@pytest.mark.parametrize(
    ("name", "asked"),
    [("DB", "${input:db}"), ("DB", "${env:DB_PASSWORD}"), ("PASSWORD_PROD", "${env:PW}")],
)
def test_a_short_key_typed_in_is_refused(name: str, asked: str) -> None:
    """Also where only the input's ``password`` or the reference says that it is a key."""
    entry = {"command": "npx", "args": ["pkg@1.2.3"], "env": {name: asked}}
    inputs = [{"id": "db", "type": "promptString", "password": True}]
    body = {
        "text": json.dumps({"servers": {"tasks": entry}, "inputs": inputs}),
        "save": True,
        "server_secrets": {"tasks": {name: "abc12"}},
    }
    store = FakeStore()
    with _client(store) as client:
        response = client.post(_IMPORT, json=body)
    assert f"Secret {name} must contain at least 8 characters" in response.text
    assert not store.connections


def test_a_header_that_carries_a_credential_is_kept_whatever_its_name() -> None:
    entry = {"url": "https://a.example.com/mcp", "headers": {"X-Upstream": _BEARER}}
    store = FakeStore()
    with _client(store) as client:
        text = json.dumps({"mcpServers": {"docs": entry}})
        response = client.post(_IMPORT, json={"text": text, "save": True})
    assert response.json()["rejected"] == []
    (row,) = store.connections.values()
    assert row["auth_config"]["header_name"] == "X-Upstream"
    assert mcp_cipher().decrypt(row["access_token_ciphertext"]) == _BEARER


@pytest.mark.parametrize(
    "folder",
    [
        "${workspaceFolder}",
        "${workspaceFolder:app}",
        "${workspaceRoot}",
        "${CLAUDE_PROJECT_DIR}",
        "${CLAUDE_PROJECT_DIR:-.}",
    ],
)
def test_the_folder_an_editor_has_open_is_the_workspace(folder: str) -> None:
    draft = _draft(folder, f"--root={folder}/docs", ROOT=f"{folder}/src")
    args, env = _started(draft, {})
    assert args == ["/workspace", "--root=/workspace/docs"]
    assert env["ROOT"] == "/workspace/src"
    assert draft.paths == ()
    assert draft.warnings == ()
