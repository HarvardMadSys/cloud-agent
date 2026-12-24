"""OpenCode's wrapper lists our plugin only where that costs the start nothing.

What the plugin does with the pinned OpenCode is in
``tests/external/test_opencode_summary_pieces.py``.
"""

import json
import os
import shutil
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType

import pytest

from cloud_agent_host.member_setup import mcp_helpers

_ROOT = Path(__file__).resolve().parents[2]
_PACKAGE = "@opencode-ai/plugin"
_VERSION = "1.18.9"


@pytest.fixture
def wrapper(tmp_path, monkeypatch) -> ModuleType:
    """The wrapper, with OpenCode at ``_VERSION`` on the PATH and nothing installed by it."""
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    loader = SourceFileLoader(
        "opencode_wrapper", str(_ROOT / "deploy/sandbox/opencode-freeinference")
    )
    module = ModuleType(loader.name)
    loader.exec_module(module)
    monkeypatch.setattr(module, "SUMMARY_PIECES", tmp_path / "pieces.ts")
    module.SUMMARY_PIECES.touch()
    cli = tmp_path / "lib" / "opencode-ai"
    (cli / "bin").mkdir(parents=True)
    (cli / "package.json").write_text(json.dumps({"version": _VERSION}))
    (cli / "bin" / "opencode").touch(mode=0o755)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "opencode").symlink_to(cli / "bin" / "opencode")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("OPENCODE_CONFIG_DIR", raising=False)
    return module


def _install(directory: Path, version: str = _VERSION, **others: str) -> Path:
    """What OpenCode leaves in one of its config directories."""
    package = directory / "node_modules" / _PACKAGE
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"version": version}))
    manifest = {"dependencies": {_PACKAGE: version, **others}}
    (directory / "package.json").write_text(json.dumps(manifest))
    lock = {"packages": {"": manifest, f"node_modules/{_PACKAGE}": {"version": version}}}
    (directory / "package-lock.json").write_text(json.dumps(lock))
    return directory


def _asks_for_more(directory: Path) -> None:
    manifest = {"dependencies": {_PACKAGE: _VERSION}, "devDependencies": {"another": "1"}}
    (directory / "package.json").write_text(json.dumps(manifest))


def test_the_plugin_is_listed_once_opencode_has_installed_its_package(wrapper, tmp_path) -> None:
    _install(tmp_path / "config" / "opencode", another="1")
    assert wrapper.summary_pieces() == [wrapper.SUMMARY_PIECES.as_uri()]

    wrapper.SUMMARY_PIECES.unlink()
    assert wrapper.summary_pieces() == []


def test_the_plugin_is_not_listed_in_a_new_chat(wrapper) -> None:
    assert wrapper.summary_pieces() == []


@pytest.mark.parametrize(
    "spoil",
    [
        lambda directory: (directory / "package-lock.json").unlink(),
        lambda directory: (directory / "package.json").unlink(),
        lambda directory: shutil.rmtree(directory / "node_modules"),
        lambda directory: shutil.rmtree(directory / "node_modules" / _PACKAGE),
        lambda directory: (directory / "package-lock.json").write_text('{"packages": '),
        lambda directory: (directory / "package-lock.json").write_text("[]"),
        _asks_for_more,
    ],
    ids=["no lock", "no manifest", "no modules", "no package", "cut off", "not a lock", "more"],
)
def test_the_plugin_is_not_listed_beside_half_an_install(wrapper, tmp_path, spoil) -> None:
    spoil(_install(tmp_path / "config" / "opencode"))
    assert wrapper.summary_pieces() == []


def test_the_plugin_is_not_listed_beside_the_package_of_another_version(wrapper, tmp_path) -> None:
    _install(tmp_path / "config" / "opencode", "1.18.8")
    assert wrapper.summary_pieces() == []


@pytest.mark.parametrize("theirs", ["home", "variable"])
def test_every_directory_that_opencode_installs_into_counts(
    wrapper, tmp_path, monkeypatch, theirs
) -> None:
    _install(tmp_path / "config" / "opencode")
    directory = tmp_path / "home" / ".opencode"
    if theirs == "variable":
        directory = tmp_path / "theirs"
        monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(directory))
    directory.mkdir(parents=True)
    assert wrapper.summary_pieces() == []

    _install(directory)
    assert wrapper.summary_pieces() == [wrapper.SUMMARY_PIECES.as_uri()]


def test_the_plugin_is_not_listed_for_an_opencode_of_unknown_version(wrapper, tmp_path) -> None:
    _install(tmp_path / "config" / "opencode")
    (tmp_path / "lib" / "opencode-ai" / "package.json").unlink()
    assert wrapper.summary_pieces() == []


def test_the_owners_plugins_stay_listed_with_and_without_ours(
    wrapper, tmp_path, monkeypatch
) -> None:
    values = {
        "OPENAI_BASE_URL": "http://gateway/v1",
        "OPENAI_API_KEY": "placeholder",
        "OPENCODE_GATEWAY_MODEL": "model",
        "OPENCODE_FREEINFERENCE_CONFIG_DIR": str(tmp_path / "activation"),
        "AGENT_PLUGIN_PATHS": '["/theirs"]',
        "AGENT_MCP_SERVERS": "{}",
    }
    # The wrapper adds to the environment, which has to be as before after the test.
    monkeypatch.setattr(os, "environ", {**os.environ, **values})
    monkeypatch.setattr(os, "execvp", lambda *_args: None)

    def listed() -> list[str]:
        wrapper.main()
        return json.loads((tmp_path / "activation" / "config.json").read_text())["plugin"]

    assert listed() == ["file:///theirs"]
    _install(tmp_path / "config" / "opencode")
    assert listed() == [wrapper.SUMMARY_PIECES.as_uri(), "file:///theirs"]


def test_the_host_and_the_image_put_the_plugin_where_the_wrapper_looks() -> None:
    source = (_ROOT / "deploy/sandbox/opencode-freeinference").read_text()
    [helper] = [h for h in mcp_helpers._helpers("opencode") if h.target.endswith(".ts")]
    assert f'SUMMARY_PIECES = Path("{helper.target}")' in source
    assert helper.mode == 0o444
    dockerfile = (_ROOT / "deploy/sandbox/Dockerfile.agent-sandbox").read_text()
    assert f"COPY deploy/sandbox/opencode-summary-pieces.ts {helper.target}" in dockerfile
