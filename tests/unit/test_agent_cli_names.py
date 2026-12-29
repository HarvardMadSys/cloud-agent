"""Which files name an agent CLI, apart from its catalog entry and its host package.

``cloud_agent_shared/runtime_catalog.py`` holds one entry for each CLI, with its facts, and
``cloud_agent_host/runtimes/`` the package that runs it. Other code asks the catalog for the fact
it needs ("can it fork", "does it report goals") and does not compare an id. The files that still
do are in the lists below: ``KEPT`` for good, and ``TO_MOVE`` until their facts have moved.

This scans the tracked files of the control plane, the host, the shared package and ``deploy/`` for
the ids of the CLIs and the names of their programs. A name in a comment or a docstring decides
nothing and does not count; outside Python, only a comment on a line of its own is known as one.
A name in a file that is named after the same CLI does not count either. The scan reads words, so
it does not see a name that code builds from parts.

A name that is not listed fails. The lists only get shorter: take an entry out when its file no
longer names the CLI, and add none for a new CLI, with one exception. A CLI that the sandbox image
carries (``image_version`` in its entry) is added to ``deploy/host/sandbox_host.sh``, which refuses
a host's override of its version, and to that file's entry in ``KEPT``.

An entry that is no longer needed fails only in a branch that changes its file. Two branches that
are each right could otherwise break ``dev`` together, when one takes out the last name and the
other brings the list.
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest

from cloud_agent_shared.runtime_catalog import RUNTIME_CATALOG

ROOT = Path(__file__).resolve().parents[2]
BACKEND = "apps/backend"
SCANNED = (
    f"{BACKEND}/cloud_agent",
    f"{BACKEND}/cloud_agent_host",
    f"{BACKEND}/cloud_agent_shared",
    "deploy",
)
#: Where the CLIs are defined, so that any of them may be named.
DEFINITIONS = (
    f"{BACKEND}/cloud_agent_shared/runtime_catalog.py",
    # The packages that serve several CLIs.
    f"{BACKEND}/cloud_agent_host/runtimes/acp/",
    f"{BACKEND}/cloud_agent_host/runtimes/http_bridge/",
    # The sandbox image and the programs in it.
    "deploy/sandbox/",
)

CLAUDE, CODEX, PI = "claude-code", "codex", "pi"
OPENCODE, KILO = "opencode", "kilo"
GROK, MUSE, ANTIGRAVITY = "grok", "muse", "antigravity"

#: Places that name a CLI for good, by the reason.
KEPT: dict[str, dict[str, set[str]]] = {
    "reads records that are stored in the CLI's own format": {
        "cloud_agent/context/context_events.py": {CLAUDE},
        "cloud_agent/context/context_profile.py": {CLAUDE, CODEX, OPENCODE, PI},
        "cloud_agent/context/context_request.py": {CLAUDE, CODEX, OPENCODE},
        "cloud_agent/domain/trajectory_events.py": {
            ANTIGRAVITY,
            CLAUDE,
            CODEX,
            GROK,
            KILO,
            MUSE,
            OPENCODE,
        },
        "cloud_agent/storage/_sql/context.py": {CLAUDE, CODEX},
        "cloud_agent/storage/repositories/context_queries.py": {CLAUDE},
        "cloud_agent_shared/event_payloads.py": {CODEX},
    },
    "answers the client of an API, inside the member's request meter or translator": {
        "cloud_agent_host/model_passthrough.py": {CODEX, PI},
        "cloud_agent_host/protocol_translator.py": {CODEX},
        "cloud_agent_shared/protocol_compat/gate.py": {CODEX},
    },
    "names a file or a format that people keep for the CLI, for any agent": {
        "cloud_agent/application/prompt_injections.py": {CLAUDE},
        "cloud_agent/mcp/config_import.py": {CLAUDE, CODEX},
    },
    "an example in a text": {
        "cloud_agent/application/model_connection_check.py": {CODEX},
        "cloud_agent/schemas/admin_hosts.py": {CLAUDE},
    },
    "the agent of a request, or of an environment's container, that names none": {
        "cloud_agent/schemas/jobs.py": {CLAUDE},
        "cloud_agent_host/environment_tests.py": {CLAUDE},
    },
    "names the image's program that forks a Claude Code session": {
        "cloud_agent_shared/shared_protocol.py": {CLAUDE},
        "deploy/host/Dockerfile.agent-runner": {CLAUDE},
    },
    # An artifact deployment has neither the catalog nor the image's Dockerfile at hand.
    # ``test_runtime_version_pins.py`` holds the list equal to both.
    "refuses an override of each version in the image": {
        "deploy/host/sandbox_host.sh": {CLAUDE, CODEX, GROK, KILO, OPENCODE, PI},
    },
    "runs one CLI as a check": {
        "deploy/local/smoke.py": {CODEX},
        "deploy/preflight/check_model_context.py": {CLAUDE},
    },
}

#: Facts and steps of one CLI that have still to move, by where they belong.
TO_MOVE: dict[str, dict[str, set[str]]] = {
    "the catalog entry": {
        "cloud_agent/application/session_fork.py": {CLAUDE},
        "cloud_agent/domain/subscriptions.py": {ANTIGRAVITY, CLAUDE, CODEX, GROK, MUSE},
        "cloud_agent_shared/subscriptions.py": {ANTIGRAVITY, CLAUDE, CODEX, GROK, MUSE},
    },
    "the CLI's package": {
        "cloud_agent_host/container/chat_sandbox_models.py": {ANTIGRAVITY, CLAUDE, GROK, MUSE},
        "cloud_agent_host/container/chat_sandbox_observation.py": {CLAUDE},
        "cloud_agent_host/container/sandbox_files.py": {CLAUDE, CODEX, KILO, OPENCODE},
        "cloud_agent_host/driver_errors.py": {ANTIGRAVITY, GROK, KILO, MUSE, PI},
        "cloud_agent_host/drivers.py": {CLAUDE, CODEX},
        "cloud_agent_host/launch/inference.py": {KILO, OPENCODE, PI},
        "cloud_agent_host/member_setup/mcp_helpers.py": {KILO, OPENCODE, PI},
        "cloud_agent_host/member_setup/member_homes.py": {CODEX, KILO, OPENCODE},
        "cloud_agent_host/member_setup/member_preparation.py": {CLAUDE},
        "cloud_agent_host/member_setup/other_plugins.py": {KILO, OPENCODE, PI},
        "cloud_agent_host/resident_transport.py": {CODEX, KILO, OPENCODE},
        "cloud_agent_host/runtimes/__init__.py": {CLAUDE, CODEX, GROK, KILO, OPENCODE, PI},
        "cloud_agent_host/subscription_sign_in.py": {ANTIGRAVITY, CLAUDE, GROK, MUSE},
    },
}

#: The words that name a CLI, its id and its program, and the CLI's id.
_WORDS = {
    word.replace("-", "_"): entry.name
    for entry in RUNTIME_CATALOG
    for word in (entry.name, entry.binary)
    if word
}
_NAMED = re.compile(rf"(?<![a-z])({'|'.join(_WORDS)})(?![a-z])")
#: A string right after one of these is a docstring, or a statement with no effect.
_STATEMENT_START = {tokenize.ENCODING, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT}
_CODE = {tokenize.NAME, tokenize.STRING, tokenize.FSTRING_MIDDLE}


def _names(text: str) -> set[str]:
    """The CLIs that ``text`` names, as a word or as a part of an identifier."""
    text = text.replace("-", "_")
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return {_WORDS[word] for form in (text, split) for word in _NAMED.findall(form.lower())}


def _code(source: str) -> str:
    """The names and the strings of a Python file, without its comments and docstrings."""
    kept: list[str] = []
    before = tokenize.ENCODING
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in (tokenize.COMMENT, tokenize.NL):
            continue
        docstring = token.type == tokenize.STRING and before in _STATEMENT_START
        if token.type in _CODE and not docstring:
            kept.append(token.string)
        before = token.type
    return "\n".join(kept)


def _without_comment_lines(source: str) -> str:
    """A script or a configuration file, without the lines that are only a ``#`` comment."""
    return re.sub(r"(?m)^\s*#.*$", "", source)


def _named_in(path: Path) -> set[str]:
    try:
        source = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return set()
    if not _names(source):
        return set()
    return _names(_code(source) if path.suffix == ".py" else _without_comment_lines(source))


def _git(*args: str) -> list[str]:
    """The files that a git command lists, or none where it fails."""
    listed = subprocess.run(["git", *args, "-z"], cwd=ROOT, capture_output=True, check=False)
    return [name for name in listed.stdout.decode().split("\0") if name]


def _scanned() -> dict[str, set[str]]:
    """The tracked files that name a CLI, where only its entry and its package should."""
    found: dict[str, set[str]] = {}
    tracked = [name for name in _git("ls-files", *SCANNED) if (ROOT / name).is_file()]
    assert tracked, "git listed no files"
    for name in tracked:
        if name.endswith(".md") or name.startswith(DEFINITIONS):
            continue
        if names := _named_in(ROOT / name) - _names(name):
            found[name] = names
    return found


def _missing(wanted: dict[str, set[str]], held: dict[str, set[str]]) -> dict[str, list[str]]:
    """What ``wanted`` has for each file that ``held`` has not."""
    left = {name: names - held.get(name, set()) for name, names in wanted.items()}
    return {name: sorted(names) for name, names in left.items() if names}


def _listed() -> dict[str, set[str]]:
    lists = [files for group in (KEPT, TO_MOVE) for files in group.values()]
    paths = [path for files in lists for path in files]
    assert len(paths) == len(set(paths)), "a file is listed twice"
    return {
        path if path.startswith("deploy/") else f"{BACKEND}/{path}": names
        for files in lists
        for path, names in files.items()
    }


def test_only_the_listed_places_name_an_agent_cli() -> None:
    found, listed = _scanned(), _listed()
    assert not _missing(found, listed), (
        "These files name an agent CLI. Ask its entry in runtime_catalog.py for the fact, or put "
        "the step in its package under cloud_agent_host/runtimes/."
    )
    # Nothing on ``dev`` itself, where a failure would stop everybody. A renamed file counts by
    # its old path too, which is the one in the list.
    changed = set(_git("diff", "--name-only", "--no-renames", "--merge-base", "origin/dev"))
    gone = _missing(listed, found)
    assert not {name: names for name, names in gone.items() if name in changed}, (
        "These files no longer name these CLIs. Take them out of the lists in this test."
    )


@pytest.mark.parametrize(
    ("source", "names"),
    [
        ('if runtime == "codex": pass', {CODEX}),
        ("from runtimes.pi import member", {PI}),
        ("class OpencodeRuntime: pass", {OPENCODE}),
        ("ensure_kilo_runtime(spec)", {KILO}),
        ("MAX_CODEX_WAIT_S = 1", {CODEX}),
        ("f'/agent-state/claude/{key}'", {CLAUDE}),
        ("label = 'OpenCode or pi'", {OPENCODE, PI}),
        ("run(['agy', '--version'])", {ANTIGRAVITY}),
        ("subprocess.PIPE; api = 'pip'", set()),
        ('def f():\n    """Codex."""\n    return 1  # pi\n', set()),
    ],
)
def test_the_scan_reads_code_and_no_prose(source: str, names: set[str]) -> None:
    assert _names(_code(source)) == names


def test_the_scan_skips_comment_lines_outside_python() -> None:
    script = "# Codex first.\n  # then pi\nrun kilo  # and grok\n"
    assert _names(_without_comment_lines(script)) == {KILO, GROK}


#: Adds a CLI to the catalog before anything reads it.
_MADE_UP = """
from cloud_agent_shared import runtime_catalog as catalog

catalog.RUNTIME_CATALOG += (
    catalog.RuntimeDefinition(
        name="made-up",
        mcp=True,
        reasoning_efforts=("low", "high"),
        npm_package="made-up-cli",
        binary="made",
        resumes_interrupted=True,
        image_version="1.2.3",
        protocol="responses",
        plugins=catalog.PluginSupport("[a-z]+@[a-z]+", marketplace=True),
        reports_goals=True,
        keeps_notes=True,
        command_tools=("run",),
        exit_code_line=catalog.ExitCodeLine(r"left with ([0-9]+)$", at_end=True),
        background_commands=catalog.BackgroundCommands(("look",), ("halt",), {"over": "completed"}),
        context_events={"compaction": ("reported", None)},
        context_snapshot=True,
        input_counts="inclusive",
        fork_counts_history=True,
        env_prefix="MADE_",
        vendor_keys=("MADE_API_KEY",),
    ),
)
cli = "made-up"
"""

#: Asks each owner of a fact in the control plane and the shared package.
_FACTS = """
from datetime import UTC, datetime
from cloud_agent.application.session_fork import _numbers_to_count
from cloud_agent.context.context_events import event_capabilities
from cloud_agent.context.context_request import SNAPSHOT_RUNTIMES
from cloud_agent.domain.execution_profiles import SHARED_SANDBOX_RUNTIME_PINS
from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.trajectory_events import EventReader
from cloud_agent.goals.models import GOAL_REPORT_RUNTIMES
from cloud_agent.domain.tool_calls import COMMAND_TOOLS
from cloud_agent_shared.environment import INFERENCE_NAMES, RESERVED_PREFIXES
from cloud_agent_shared.trajectory.records import End
from cloud_agent_shared.model_connections import protocol_plan, runtime_plans
from cloud_agent_shared.native_memories import keeps_native_memory
from cloud_agent_shared.plugins import supported_plugin_runtimes, validate_sandbox_plugins

assert cli in catalog.registered_runtimes()
assert cli in catalog.runtimes_supporting_mcp()
assert cli in catalog.downloadable_runtimes()
assert catalog.runtime_forks(cli) and catalog.runtime_resumes_interrupted(cli)
assert catalog.runtime_reasoning_efforts()[cli] == ["low", "high"]
assert SHARED_SANDBOX_RUNTIME_PINS[cli] == "1.2.3"
assert protocol_plan(cli, ["responses"]).mode == "direct"
assert runtime_plans(["chat_completions"])[cli].mode == "translated"
assert cli in supported_plugin_runtimes()
plugin = {"plugin": "a@b", "marketplace": "owner/repo"}
assert validate_sandbox_plugins(cli, [plugin]) == [plugin]
assert cli in GOAL_REPORT_RUNTIMES
assert keeps_native_memory(cli)
assert COMMAND_TOOLS[cli] == ("run",)
assert [row.support for row in event_capabilities([cli])] == ["reported"]
assert cli in SNAPSHOT_RUNTIMES
reader = EventReader(cli)
counts = {"usage_id": "u", "input_tokens": 5, "cache_read_input_tokens": 3, "output_tokens": 1}
reader.read(ReportedEvent("usage", counts, 1, None))
assert any(getattr(record, "facts", {}).get("prompt_tokens") == 5 for record in reader.records)
launched = {"tool_use_id": "c", "structured_output": {"backgroundTaskId": "b"}}
failed = {"tool_use_id": "d", "is_error": True, "content": "it left with 7"}
for name, payload in (
    ("tool_use", {"name": "run", "id": "c"}),
    ("tool_result", launched),
    ("tool_use", {"name": "halt", "id": "s", "input": {"task_id": "b"}}),
    ("tool_result", {"tool_use_id": "s"}),
    ("tool_use", {"name": "run", "id": "d"}),
    ("tool_result", failed),
):
    reader.read(ReportedEvent(name, payload, 1, datetime.now(UTC)))
ends = [record for record in reader.records if isinstance(record, End)]
assert [end.state for end in ends] == ["done", "stopped", "failed"], ends
assert ends[-1].facts["exit_code"] == 7
assert _numbers_to_count({"runtime_id": cli, "latest_native_turn_no": 3}).latest == 3
assert "MADE_" in RESERVED_PREFIXES and "MADE_API_KEY" in INFERENCE_NAMES
"""

#: The ``cli`` module of the package that runs it.
_PACKAGE = """
from cloud_agent_host.runtimes import AgentRuntime
from cloud_agent_host.runtimes.member_launch import MemberLaunch
from cloud_agent_host.runtimes.registry import AgentCli
from cloud_agent_shared.runtime_catalog import runtime_definition


class MadeUpRuntime(AgentRuntime):
    name = "made-up"
    binary = "made"
    definition = runtime_definition(name)
    vendor_host = "api.made-up.example"


class MadeUpSession:
    def __init__(self, driver, context, *, resume_session_id=None):
        self.driver = driver


LAUNCH = MemberLaunch()
CLIS = (
    AgentCli(MadeUpRuntime, MadeUpSession, LAUNCH, mid_turn=True, notes_dir="/agent-state/notes"),
)
"""

#: Asks the host for it, once its package is beside the others.
_HOST = """
import sys

from cloud_agent_host import runtimes

runtimes.__path__.append(sys.argv[1])

from cloud_agent_host.native_memories import NATIVE_MEMORY_DIRS
from cloud_agent_host.runtimes.live import get_driver, member_launch
from cloud_agent_host.runtimes.made_up import cli as package

assert runtimes.registered_runtimes() == catalog.registered_runtimes()
assert type(runtimes.get_runtime(cli)) is package.MadeUpRuntime
driver = get_driver(cli)
assert driver.mid_turn
assert type(driver.launch_live(None)) is package.MadeUpSession
assert member_launch(cli) is package.LAUNCH
assert not runtimes.meters_direct_plan(cli, "https://api.made-up.example/v1")
assert runtimes.meters_direct_plan(cli, "https://api.provider.example/v1")
assert NATIVE_MEMORY_DIRS[cli] == "/agent-state/notes"
"""


def _run(program: str, *args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", program, *args], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_a_made_up_cli_needs_only_its_catalog_entry_outside_the_host() -> None:
    """The control plane and the shared rules take every fact of a new CLI from its entry."""
    _run(_MADE_UP + _FACTS)


def test_the_host_finds_a_made_up_cli_by_its_package(tmp_path: Path) -> None:
    """The host takes a new CLI's adapter, session and launch steps from its package alone."""
    package = tmp_path / "made_up"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "cli.py").write_text(_PACKAGE, encoding="utf-8")
    _run(_MADE_UP + _HOST, str(tmp_path))
