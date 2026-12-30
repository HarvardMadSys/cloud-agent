"""Regressions for the review findings on PR #190."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.support.model_urls import connection_url

from cloud_agent.mcp import oauth


class TestClientAuthentication:
    """The negotiated mechanism, not a preferred one."""

    def _request(self, method: str, secret: str = "s:cret") -> oauth.TokenRequest:
        return oauth.TokenRequest(
            url="https://auth.example.com/token",
            data={"grant_type": "authorization_code"},
            client=oauth.ClientIdentity(
                client_id="cid",
                registration="preregistered",
                client_secret=secret,
                auth_method=method,
            ),
        )

    def test_basic_sends_a_header_and_keeps_the_secret_out_of_the_body(self) -> None:
        """Both would be a third thing the server never agreed to."""
        request = self._request("client_secret_basic")
        assert "authorization" in request.headers()
        assert "client_secret" not in request.form()

    def test_the_basic_credentials_are_form_encoded_before_being_joined(self) -> None:
        """A colon in the secret is legal and would otherwise split it."""
        import base64

        request = self._request("client_secret_basic", secret="a:b")
        encoded = request.headers()["authorization"].removeprefix("Basic ")
        assert base64.b64decode(encoded).decode() == "cid:a%3Ab"

    def test_a_public_client_sends_neither(self) -> None:
        """There is no secret to send, and an empty one is not a credential."""
        request = oauth.TokenRequest(
            url="https://auth.example.com/token",
            data={"grant_type": "authorization_code"},
            client=oauth.ClientIdentity(client_id="cid", registration="dcr"),
        )
        assert "client_secret" not in request.form()
        assert "authorization" not in request.headers()


class TestTheRuntimeRelayEntry:
    """Which endpoint the adapters point a CLI at."""

    _BASE = "http://agent-mcp:8000"

    def _config(self, server_ids: tuple[str, ...]) -> Any:
        from cloud_agent_host.cli_connection import RuntimeMCPConfig

        return RuntimeMCPConfig(server_ids=server_ids, base_url=self._BASE, credential="ajt-token")

    def test_claude_code_gets_one_entry_at_the_merged_endpoint(self) -> None:
        """The exact URL matters: an alias in it would put the protocol back in the CLI."""
        from cloud_agent_host.runtimes import MERGED_MCP_SERVER_NAME, ClaudeCodeRuntime

        argv, _env = ClaudeCodeRuntime().prepare_live(
            workdir="/w",
            model="glm-5.1",
            model_base_url=connection_url("claude-code"),
            credential="agr-credential",
            mcp_config=self._config(("github", "docs")),
        )
        servers = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]
        assert servers == {
            MERGED_MCP_SERVER_NAME: {
                "type": "http",
                "url": f"{self._BASE}/v1/agent/mcp",
                "timeout": 1560000,
                "headers": {"Authorization": "Bearer ${AGENT_MCP_TOKEN}"},
            }
        }

    @pytest.mark.parametrize("runtime_name", ["OpencodeRuntime", "PiRuntime"])
    def test_the_wrapper_runtimes_get_the_same_single_entry(self, runtime_name: str) -> None:
        """Two connections, one URL: the merged host already namespaces by alias."""
        from cloud_agent_host import runtimes

        runtime = getattr(runtimes, runtime_name)()
        _argv, env = runtime.prepare_live(
            workdir="/w",
            model="glm-5.1",
            model_base_url=connection_url(runtime.name),
            credential="agr-credential",
            mcp_config=self._config(("github", "docs")),
        )
        assert json.loads(env[runtimes.MCP_SERVERS_ENV]) == {
            runtimes.MERGED_MCP_SERVER_NAME: f"{self._BASE}/v1/agent/mcp"
        }

    def test_a_run_with_no_connections_is_not_told_about_the_relay(self) -> None:
        """An endpoint a run must not use is an endpoint it should not be given."""
        from cloud_agent_host.runtimes import ClaudeCodeRuntime

        argv, _env = ClaudeCodeRuntime().prepare_live(
            workdir="/w",
            model="glm-5.1",
            model_base_url=connection_url("claude-code"),
            credential="agr-credential",
            mcp_config=self._config(()),
        )
        assert json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"] == {}
