"""Keep control-plane discovery aligned with executable host adapters."""

from __future__ import annotations

import copy
import subprocess
import sys
from typing import TYPE_CHECKING, get_type_hints

import pytest

from cloud_agent_host import runtimes
from cloud_agent_host.driver_errors import session_gone
from cloud_agent_host.runtimes.registry import agent_clis
from cloud_agent_shared import runtime_catalog
from cloud_agent_shared.subscriptions import subscription_vendor

if TYPE_CHECKING:
    from pathlib import Path


def test_public_runtime_factory_annotations_remain_resolvable() -> None:
    """Callers can inspect factory contracts through the existing public API."""
    expected = {
        runtimes.get_runtime: {"name": str, "return": runtimes.AgentRuntime},
        runtimes.registered_runtimes: {"return": list[str]},
        runtime_catalog.registered_runtimes: {"return": list[str]},
        runtime_catalog.runtimes_supporting_mcp: {"return": list[str]},
        runtime_catalog.runtime_reasoning_efforts: {"return": dict[str, list[str]]},
    }
    for factory, expected_hints in expected.items():
        assert get_type_hints(factory) == expected_hints


def test_shared_catalog_matches_the_host_registry() -> None:
    """Admission advertises the same IDs and capabilities the host can run."""
    assert runtime_catalog.registered_runtimes() == runtimes.registered_runtimes()

    definitions = runtime_catalog.RUNTIME_CATALOG
    assert len({definition.name for definition in definitions}) == len(definitions)
    for definition in definitions:
        adapter = runtimes.get_runtime(definition.name)
        assert adapter.definition is definition


def test_a_sign_in_starts_the_program_that_a_turn_starts() -> None:
    """The sign-in in the Terminal takes the name from the catalog, and a turn from the adapter."""
    signs_in = [e for e in runtime_catalog.RUNTIME_CATALOG if subscription_vendor(e.name)]
    assert signs_in
    for entry in signs_in:
        assert runtimes.get_runtime(entry.name).binary == entry.binary


def test_the_host_knows_where_each_cli_keeps_its_notes() -> None:
    """Without the directory the host would import no notes, and say nothing."""
    keeps = {entry.name for entry in runtime_catalog.RUNTIME_CATALOG if entry.keeps_notes}
    assert keeps == {name for name, cli in agent_clis().items() if cli.notes_dir}


def _add_package(monkeypatch: pytest.MonkeyPatch, parent: Path, name: str) -> Path:
    """An empty package beside the CLIs' own, for this test."""
    package = parent / name
    package.mkdir()
    (package / "__init__.py").touch()
    monkeypatch.setattr(runtimes, "__path__", [*runtimes.__path__, str(parent)])
    return package


def test_a_package_without_a_cli_module_stops_the_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _add_package(monkeypatch, tmp_path, "shared_code")
    with pytest.raises(ImportError, match=r"runtimes\.shared_code has no cli module"):
        agent_clis.__wrapped__()


def test_two_packages_cannot_list_one_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    package = _add_package(monkeypatch, tmp_path, "zz_copy")
    source = "from cloud_agent_host.runtimes.pi.cli import CLIS as CLIS\n"
    (package / "cli.py").write_text(source, encoding="utf-8")
    with pytest.raises(ValueError, match=r"runtimes\.pi and .*runtimes\.zz_copy both list .*'pi'"):
        agent_clis.__wrapped__()


def test_discovery_returns_independent_mutable_projections() -> None:
    """A caller editing its response cannot change another job's admission."""
    expected = copy.deepcopy(
        (
            runtime_catalog.registered_runtimes(),
            runtime_catalog.runtimes_supporting_mcp(),
            runtime_catalog.runtime_reasoning_efforts(),
        )
    )
    names = runtime_catalog.registered_runtimes()
    names.clear()
    mcp_names = runtime_catalog.runtimes_supporting_mcp()
    mcp_names.clear()
    efforts = runtime_catalog.runtime_reasoning_efforts()
    efforts["claude-code"].clear()
    efforts.pop("codex")

    assert (
        runtime_catalog.registered_runtimes(),
        runtime_catalog.runtimes_supporting_mcp(),
        runtime_catalog.runtime_reasoning_efforts(),
    ) == expected


def test_a_reader_cannot_change_an_entry() -> None:
    """Every request reads the same entries."""
    for definition in runtime_catalog.RUNTIME_CATALOG:
        with pytest.raises(TypeError):
            definition.context_events["mode"] = ("reported", None)  # type: ignore[index]


@pytest.mark.parametrize(
    ("runtime", "shown", "in_the_message"),
    [
        ("claude-code", "Claude Code", "Claude Code"),
        ("codex", "Codex", "Codex"),
        ("pi", "pi", "Pi"),
        ("opencode", "OpenCode", "OpenCode"),
        ("kilo", "Kilo Code", "Kilo"),
        ("grok", "Grok Build", "grok"),
        ("muse", "Muse Code", "muse"),
        ("antigravity", "Antigravity", "antigravity"),
    ],
)
def test_the_names_that_people_are_shown(runtime: str, shown: str, in_the_message: str) -> None:
    definition = runtime_catalog.runtime_definition(runtime)
    assert definition is not None
    assert definition.display_name == shown
    assert str(session_gone(runtime)).startswith(f"{in_the_message} no longer has this chat's")


def test_a_session_may_give_the_name_of_its_agent_itself() -> None:
    assert str(session_gone("Grok Build")).startswith("Grok Build no longer has this chat's")


def test_every_entry_has_a_display_name() -> None:
    assert all(definition.display_name for definition in runtime_catalog.RUNTIME_CATALOG)


def test_only_acp_chats_cannot_be_forked() -> None:
    """ACP has no fork; every other live protocol forks at a turn."""
    assert [d.name for d in runtime_catalog.RUNTIME_CATALOG if not d.fork] == [
        "grok",
        "muse",
        "antigravity",
    ]
    assert runtime_catalog.runtime_forks("codex")
    assert not runtime_catalog.runtime_forks("grok")
    assert not runtime_catalog.runtime_forks("muse")
    # An id nobody registered forks nothing.
    assert not runtime_catalog.runtime_forks("no-such-runtime")


def test_catalog_import_does_not_load_host_implementation() -> None:
    """A fresh control-plane process can discover runtimes without host code."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from cloud_agent_shared import runtime_catalog; "
            "assert runtime_catalog.registered_runtimes(); "
            "assert not any(name == 'cloud_agent_host' or "
            "name.startswith('cloud_agent_host.') for name in sys.modules)",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "message",
    ["/clear", "/new", "/reset", "/clear now", "/new\tone", "/reset\nand go on", "/clear\ufeffx"],
)
def test_claude_resets_its_session_on_these_messages(message: str) -> None:
    """As the pinned CLI reads them: the command alone, or before any white space."""
    assert runtime_catalog.CLAUDE_CODE.resets_session(message)
    assert not runtime_catalog.CODEX.resets_session(message)


@pytest.mark.parametrize(
    "message",
    [
        "/clearance",
        "/new-feature",
        "/reset/password is broken",
        "/clear.",
        "/new,x",
        "/CLEAR",
        " /clear",
        "please /clear",
        "say\n/clear",
        "/compact",
        "//clear",
        "/ clear",
    ],
)
def test_claude_takes_these_messages_as_text(message: str) -> None:
    assert not runtime_catalog.CLAUDE_CODE.resets_session(message)
