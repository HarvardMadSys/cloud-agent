"""The pinned OpenCode still calls the hooks that limit one summary of a chat.

``opencode-summary-pieces.ts`` uses two hooks that OpenCode names experimental. Without
them a chat too long to be summarized at once ends, as before there were pieces.

Runs OpenCode with the image's own bridge, wrapper and plugin: once with a network, for
the package that it installs for plugins, and then without. By hand: ``MCP_TEST_SANDBOX_IMAGE=<image> pytest -m external
tests/external/test_opencode_summary_pieces.py``. Only the model is fake.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.cli_connection import ExactBaseUrl
from cloud_agent_host.runtimes import OpencodeRuntime

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.external
_SUPPORT = pathlib.Path(__file__).resolve().parents[1] / "support"

#: An owner's plugin on the same hooks, which also replaces the list of messages.
_OWNERS_PLUGIN = """
export const Owner = async () => ({
  "experimental.session.compacting": async (_input, output) => {
    output.context.push("from the owner's plugin")
  },
  "experimental.chat.messages.transform": async (_input, output) => {
    output.messages = [...output.messages]
  },
})
"""


def _docker(*args: str, timeout: float = 300) -> str:
    command = ["docker", *args]
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    assert result.returncode == 0, result.stderr[-4000:]
    return result.stdout


@pytest.fixture
def container(tmp_path) -> Iterator[str]:
    image = os.environ.get("MCP_TEST_SANDBOX_IMAGE")
    if not image:
        pytest.skip("set MCP_TEST_SANDBOX_IMAGE to the sandbox image under test")
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "package.json").write_text(json.dumps({"name": "owner", "main": "index.js"}))
    (plugin / "index.js").write_text(_OWNERS_PLUGIN)
    for path in (tmp_path, plugin, *plugin.iterdir()):
        path.chmod(0o755)
    volumes = ["-v", f"{_SUPPORT}:/support:ro", "-v", f"{plugin}:/owner:ro"]
    run = ["run", "-d", "--rm", *volumes, "--entrypoint", "sleep", image, "900"]
    started = _docker(*run).strip()
    try:
        yield started
    finally:
        subprocess.run(
            ["docker", "rm", "-f", "--volumes", started], capture_output=True, check=False
        )


def test_a_chat_too_long_to_be_summarized_at_once_is_summarized_in_pieces(container) -> None:
    argv, env = OpencodeRuntime().prepare_live(
        workdir="/tmp/work",
        model="test-model",
        model_base_url=ExactBaseUrl("http://127.0.0.1:8900/v1"),
        credential="placeholder",
        session_state_dir="/tmp/state",
        activation_dir="/tmp/activation",
    )
    env |= {"HOME": "/tmp/home"}
    script = 'mkdir -p /tmp/home /tmp/work && cd /tmp/work && exec python3 /support/"$0" "$@"'

    def probe(what: str, **more: str) -> str:
        names = [text for item in {**env, **more}.items() for text in ("-e", "=".join(item))]
        run = [container, "bash", "-c", script, "summary_pieces_probe.py", what, *argv]
        return _docker("exec", *names, *run)

    probe("install")
    _docker("network", "disconnect", "bridge", container)
    seen = json.loads(probe("chat", AGENT_PLUGIN_PATHS='["/owner"]'))

    assert set(seen["ends"]) == {"completed"}, seen["ends"]
    first, *summaries, answer = seen["requests"]
    assert first["agent"] and not first["fits"]
    assert answer["agent"] and answer["fits"]
    assert not any(request["agent"] for request in summaries)
    # OpenCode's own summary is refused, and then each piece takes in what follows the last.
    assert not summaries[0]["fits"]
    pieces = [request for request in summaries if request["fits"]]
    assert len(pieces) > 1
    assert [request["first"] for request in pieces] == [True] + [False] * (len(pieces) - 1)
    assert all(request["owner_plugin"] for request in summaries)
