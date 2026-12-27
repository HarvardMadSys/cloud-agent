"""The fields of a claim whose turn selected none of them, for tests that write one by hand."""

from __future__ import annotations

from typing import Any

CLAIM_DEFAULTS: dict[str, Any] = {
    "parent_job_id": None,
    "turn_no": 1,
    "base_sha": None,
    "repositories": [],
    "setup_script": None,
    "environment": None,
    "environment_snapshot": None,
    "ssh_access": None,
    "model_connection": None,
    "kept_login": None,
    "native_memory_import": False,
    "execution_profile": "trusted-v1",
    "clone_token": None,
    "metadata": None,
    "mcp_bindings": [],
    "sandbox_mcp_servers": [],
    "context_injections": [],
    "thread_sandbox": None,
    "reasoning_effort": None,
    "runtime_version": None,
    "plugins": [],
    "thread_attachment_count": 0,
    "turn_attachment_count": 0,
}
