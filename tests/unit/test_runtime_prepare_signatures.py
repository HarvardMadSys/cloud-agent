"""Every registered runtime accepts the call its live session actually makes."""

from __future__ import annotations

from typing import Any

import pytest
from tests.support.model_urls import connection_url

from cloud_agent_host.runtimes import (
    EMPTY_RUNTIME_MCP_CONFIG,
    get_runtime,
    registered_runtimes,
)
from cloud_agent_host.runtimes.base import SubscriptionBaseUrl

#: Where each ACP CLI's owner signs in: the only source it runs on.
_ACP_ORIGINS = {
    "grok": "https://cli-chat-proxy.grok.com",
    "muse": "https://api.meta.ai",
    "antigravity": "https://cloudcode-pa.googleapis.com",
}


def _session_call(name: str) -> dict[str, Any]:
    """What ``name``'s session passes; kept in step by hand, so a changed call must be seen here."""
    call = {
        "workdir": "/workspace",
        "model": "glm-5.1",
        "credential": "agr.fake.fake",
        "mcp_config": EMPTY_RUNTIME_MCP_CONFIG,
        "reasoning_effort": None,
        "resume_session_id": None,
    }
    if name == "claude-code":
        return {
            **call,
            "model_base_url": connection_url(name),
            "config_dir": "/agent-state/claude",
            "cli_version": "2.1.337",
            "context_length": None,
        }
    call |= {
        "session_state_dir": "/agent-state/chat",
        "activation_dir": "/run/agent-activation/runtime",
    }
    if name not in _ACP_ORIGINS:
        return {**call, "model_base_url": connection_url(name)}
    return {
        **call,
        "model_base_url": SubscriptionBaseUrl(_ACP_ORIGINS[name]),
        "credential": "",
        "config_dir": f"/home/agent-member-0/.{name}-members/home",
        "login_dir": "/run/agent-members/0/logins/chat",
    }


@pytest.mark.parametrize("name", registered_runtimes())
def test_prepare_live_accepts_its_sessions_call(name: str) -> None:
    """A registered runtime cannot refuse the only call it will ever get."""
    argv, env = get_runtime(name).prepare_live(**_session_call(name))
    assert argv, f"{name} produced no command"
    assert isinstance(env, dict)
