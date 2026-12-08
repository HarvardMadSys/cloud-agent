"""The pinned Claude CLI compacts at the window it assumed before 2.1.285.

Claude Code 2.1.285 gave a session behind a custom ``ANTHROPIC_BASE_URL`` the
1M context window of a model that has one, and 2.1.323 assumes 1M rather than
200K for a model id it does not recognize, the ids a gateway serves. Every
Cloud Agent launch sets its own ``ANTHROPIC_BASE_URL``, and the platform does
not know a gateway model's real window; a session that compacts only near 1M
behind an upstream that serves less "can fail every turn until ``/clear``"
(2.1.323). So the runtime keeps the 200K the pinned CLI assumed before
(``CLAUDE_CODE_DISABLE_1M_CONTEXT``), and the CLI's own report of the window,
``result.modelUsage[*].contextWindow``, says so. The control shows the variable
is what holds it there.

Run by hand with ``pytest -m external tests/external/test_claude_context_window.py``
after a Claude Code version bump.
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil

import pytest
from tests.support.claude_cli import ClaudeCli, FakeAnthropicGateway

from cloud_agent_host.runtimes import ClaudeCodeRuntime

pytestmark = pytest.mark.external

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _pinned_cli_version() -> str:
    dockerfile = (_REPO_ROOT / "deploy/sandbox/Dockerfile.agent-sandbox").read_text()
    match = re.search(r"^ARG CLAUDE_CODE_VERSION=(\S+)$", dockerfile, re.MULTILINE)
    assert match, "the sandbox Dockerfile no longer pins CLAUDE_CODE_VERSION"
    return match.group(1)


@pytest.fixture(autouse=True)
def _needs_npx():
    if shutil.which("npx") is None:
        pytest.skip("npx is required to run the pinned CLI")


def _windows(tmp_path, monkeypatch, model: str, *, disable_1m: bool) -> dict[str, int]:
    for key in tuple(os.environ):
        if key.startswith(("ANTHROPIC_DEFAULT_", "CLAUDE_CODE_")):
            monkeypatch.delenv(key)
    gateway = FakeAnthropicGateway()
    workdir = tmp_path / "work"
    config = tmp_path / "config"
    workdir.mkdir()
    config.mkdir()
    _argv, runtime_env = ClaudeCodeRuntime().prepare_live(
        workdir=str(workdir),
        model=model,
        model_base_url=f"http://127.0.0.1:{gateway.port}",
        credential="window-key",
    )
    if not disable_1m:
        assert runtime_env.pop("CLAUDE_CODE_DISABLE_1M_CONTEXT") == "1"
    cli = ClaudeCli(
        version=_pinned_cli_version(),
        workdir=workdir,
        config_dir=config,
        gateway_port=gateway.port,
        credential="window-key",
        model=model,
        extra_env=runtime_env,
    )
    try:
        result = cli.turn("say ok")
    finally:
        cli.close()
        gateway.close()
    assert result is not None, "the turn never settled"
    usage = result.get("modelUsage")
    assert isinstance(usage, dict) and usage, f"no modelUsage in {result}"
    return {name: entry.get("contextWindow") for name, entry in usage.items()}


@pytest.mark.parametrize("model", ["deepseek-v4-flash", "claude-opus-5-5"])
def test_the_runtime_keeps_the_200k_window(tmp_path, monkeypatch, model):
    """A gateway's model and a 1M Claude model alike compact at 200K."""
    windows = _windows(tmp_path, monkeypatch, model, disable_1m=True)
    assert windows == {model: 200_000}


@pytest.mark.parametrize("model", ["deepseek-v4-flash", "claude-opus-5-5"])
def test_without_the_variable_the_cli_assumes_1m(tmp_path, monkeypatch, model):
    """The control: the pinned CLI's own assumption behind a custom base URL."""
    windows = _windows(tmp_path, monkeypatch, model, disable_1m=False)
    assert windows == {model: 1_000_000}
