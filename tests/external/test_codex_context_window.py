"""The pinned Codex takes the windows the platform says it does.

Codex compacts a chat by a window it assumes, and the platform tells it only a smaller one
(``CodexRuntime.context_config``). Run this after a Codex version bump, with
``CLOUD_AGENT_PINNED_CLI_DIR`` naming an npm prefix that holds the pin::

    pytest -m external tests/external/test_codex_context_window.py
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest
from tests.external.test_codex_tool_windows_cli import _Provider
from tests.external.test_model_protocol_compat_cli import _pinned

from cloud_agent_host.cli_connection import ExactBaseUrl
from cloud_agent_host.container.sandbox import _PopenProcess
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes.codex.adapter import NATIVE_LAUNCHER, CodexRuntime
from cloud_agent_host.runtimes.live import get_driver

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.external

#: The part of a window Codex uses.
_USED = 0.95


def _environment(home: Path) -> dict[str, str]:
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home)}


def _window(tmp_path: Path, model: str, listed: int | None) -> int:
    """The window a turn on ``model`` reports when its provider lists ``listed``."""
    binary = _pinned("codex")
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    provider = _Provider([])

    def spawn(argv: list[str], env: dict[str, str]) -> _PopenProcess:
        return _PopenProcess(
            subprocess.Popen(
                [binary, *argv[len(NATIVE_LAUNCHER) + 1 :]],
                env={**env, **_environment(home)},
                cwd=work,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        )

    session = get_driver("codex").launch_live(
        LaunchContext(
            workdir=str(work),
            model_base_url=ExactBaseUrl(provider.url),
            credential="test-model-key",
            state_dir=str(home),
            session_state_dir=str(home),
            activation_dir=str(home),
            spawn_live=spawn,
            model_context_length=listed,
        )
    )
    try:
        turn = session.start_turn(TurnInput(prompt="go", model=model))
        usage = [event.payload for event in turn.iter_events() if event.event_type == "usage"]
        assert turn.wait().status == "completed"
    finally:
        session.close()
        provider.close()
    return usage[-1]["context_window"]


@pytest.mark.parametrize(
    ("listed", "window"),
    [
        (None, CodexRuntime.ASSUMED_CONTEXT_WINDOW),
        (65_536, 65_536),
        (1_050_000, CodexRuntime.ASSUMED_CONTEXT_WINDOW),
    ],
)
def test_codex_uses_the_size_of_a_model_it_does_not_know_up_to_the_one_it_assumes(
    tmp_path, listed, window
):
    assert _window(tmp_path, "a-model-codex-does-not-know", listed) == int(window * _USED)


def test_codex_keeps_the_windows_of_the_models_it_knows(tmp_path):
    catalog = subprocess.run(
        [_pinned("codex"), "debug", "models", "--bundled"],
        env=_environment(tmp_path),
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    known = {
        model["slug"]: model["context_window"] for model in json.loads(catalog.stdout)["models"]
    }
    # So a size the platform passes on never raises one.
    assert min(known.values()) >= CodexRuntime.ASSUMED_CONTEXT_WINDOW
    model, window = next(iter(known.items()))
    assert _window(tmp_path, model, 1_050_000) == int(window * _USED)
