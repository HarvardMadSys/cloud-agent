"""An agent CLI is named in its catalog entry and its host package, and nowhere else.

``cloud_agent_shared/runtime_catalog.py`` holds one entry for each CLI, with its facts, and
``cloud_agent_host/runtimes/`` the package that runs it. Any other code asks the catalog for the
fact it needs ("can it fork", "does it report goals") and never compares an id.

This scans the code of the control plane, the host, the shared package and ``deploy/`` for the
names of the CLIs, and holds what it finds equal to the lists below. A name in a comment or a
docstring decides nothing and does not count, and neither does one in a file that is named after
the same CLI. The lists only get shorter: take an entry out when its file no longer names the CLI,
and add none for a new CLI.
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest

from cloud_agent_shared.runtime_catalog import registered_runtimes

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
        "cloud_agent/file_activity/normalize.py": {CODEX},
        "cloud_agent/file_activity/scan.py": {CODEX},
        "cloud_agent/storage/_sql/attempt_rollups.py": {KILO, OPENCODE},
        "cloud_agent/storage/_sql/context.py": {CLAUDE, CODEX},
        "cloud_agent/storage/_sql/file_activity.py": {CODEX},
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
    "pins the image's program that forks a Claude Code session": {
        "cloud_agent_shared/shared_protocol.py": {CLAUDE},
    },
    "runs one CLI as a check": {
        "deploy/local/smoke.py": {CODEX},
        "deploy/preflight/check_model_context.py": {CLAUDE},
    },
}

#: Facts and steps of one CLI that have still to move, by where they belong.
TO_MOVE: dict[str, dict[str, set[str]]] = {
    "the catalog entry": {
        "cloud_agent/domain/subscriptions.py": {ANTIGRAVITY, CLAUDE, CODEX, GROK, MUSE},
        "cloud_agent_shared/subscriptions.py": {ANTIGRAVITY, CLAUDE, CODEX, GROK, MUSE},
    },
    "the CLI's package": {
        "cloud_agent_host/container/chat_sandbox.py": {KILO},
        "cloud_agent_host/container/chat_sandbox_members.py": {CODEX},
        "cloud_agent_host/container/chat_sandbox_models.py": {ANTIGRAVITY, CLAUDE, GROK, MUSE},
        "cloud_agent_host/container/chat_sandbox_observation.py": {CLAUDE},
        "cloud_agent_host/container/chat_sandbox_workspace.py": {CLAUDE, CODEX, KILO, OPENCODE},
        "cloud_agent_host/driver_errors.py": {CLAUDE, CODEX, KILO, OPENCODE, PI},
        "cloud_agent_host/drivers.py": {CLAUDE, CODEX},
        "cloud_agent_host/launch/inference.py": {KILO, OPENCODE, PI},
        "cloud_agent_host/member_setup/mcp_helpers.py": {KILO, OPENCODE, PI},
        "cloud_agent_host/member_setup/member_homes.py": {CODEX, KILO, OPENCODE},
        "cloud_agent_host/member_setup/member_preparation.py": {CLAUDE},
        "cloud_agent_host/member_setup/other_plugins.py": {KILO, OPENCODE, PI},
        "cloud_agent_host/native_memories.py": {CLAUDE},
        "cloud_agent_host/resident_transport.py": {CODEX, KILO, OPENCODE},
        "cloud_agent_host/runtimes/__init__.py": {CLAUDE, CODEX, GROK, KILO, OPENCODE, PI},
        "cloud_agent_host/runtimes/base.py": {CLAUDE},
        "cloud_agent_host/runtimes/live.py": {
            ANTIGRAVITY,
            CLAUDE,
            CODEX,
            GROK,
            KILO,
            MUSE,
            OPENCODE,
            PI,
        },
        "cloud_agent_host/runtimes/registry.py": {
            ANTIGRAVITY,
            CLAUDE,
            CODEX,
            GROK,
            KILO,
            MUSE,
            OPENCODE,
            PI,
        },
        "cloud_agent_host/subscription_sign_in.py": {ANTIGRAVITY, CLAUDE, GROK, MUSE},
    },
    "a list that is read from the catalog or the image": {
        "deploy/host/Dockerfile.agent-runner": {CLAUDE, KILO, OPENCODE, PI},
        "deploy/host/sandbox_host.sh": {CLAUDE, CODEX, GROK, KILO, OPENCODE, PI},
        "deploy/release/build_host_bundle.py": {CLAUDE, CODEX, KILO, OPENCODE, PI},
        "deploy/release/smoke.py": {CLAUDE, CODEX, GROK, KILO, OPENCODE, PI},
    },
}

#: How code spells an id, where that is not the id itself.
SPELLED = {CLAUDE: "claude"}
_WORDS = {SPELLED.get(name, name).replace("-", "_"): name for name in registered_runtimes()}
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


def _named_in(path: Path) -> set[str]:
    try:
        source = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return set()
    found = _names(source)
    return _names(_code(source)) if found and path.suffix == ".py" else found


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
    found: dict[str, set[str]] = {}
    for root in SCANNED:
        for path in sorted((ROOT / root).rglob("*")):
            name = path.relative_to(ROOT).as_posix()
            if (
                path.is_file()
                and path.suffix not in {".md", ".pyc"}
                and not name.startswith(DEFINITIONS)
                and (names := _named_in(path) - _names(name))
            ):
                found[name] = names
    listed = _listed()
    new = {name: names - listed.get(name, set()) for name, names in found.items()}
    gone = {name: names - found.get(name, set()) for name, names in listed.items()}
    assert not {name: sorted(names) for name, names in new.items() if names}, (
        "These files name an agent CLI. Ask its entry in runtime_catalog.py for the fact, or put "
        "the step in its package under cloud_agent_host/runtimes/."
    )
    assert not {name: sorted(names) for name, names in gone.items() if names}, (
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
        ("subprocess.PIPE; api = 'pip'", set()),
        ('def f():\n    """Codex."""\n    return 1  # pi\n', set()),
    ],
)
def test_the_scan_reads_code_and_no_prose(source: str, names: set[str]) -> None:
    assert _names(_code(source)) == names


#: Adds a CLI to the catalog before anything reads it, and asks each owner of a fact.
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
        context_events={"compaction": ("reported", None)},
        context_snapshot=True,
        input_counts="inclusive",
        fork_counts_history=True,
        env_prefix="MADE_",
        vendor_keys=("MADE_API_KEY",),
    ),
)

from cloud_agent.application.session_fork import _numbers_to_count
from cloud_agent.context.command_executions import runtime_command_tools
from cloud_agent.context.context_events import event_capabilities
from cloud_agent.context.context_request import SNAPSHOT_RUNTIMES
from cloud_agent.domain.execution_profiles import SHARED_SANDBOX_RUNTIME_PINS
from cloud_agent.domain.thread_stats import DISJOINT_INPUT_RUNTIMES, INCLUSIVE_INPUT_RUNTIMES
from cloud_agent.goals.models import GOAL_REPORT_RUNTIMES
from cloud_agent.storage._sql import command_executions as command_sql
from cloud_agent_shared.environment import INFERENCE_NAMES, RESERVED_PREFIXES
from cloud_agent_shared.model_connections import protocol_plan, runtime_plans
from cloud_agent_shared.native_memories import keeps_native_memory
from cloud_agent_shared.plugins import supported_plugin_runtimes, validate_sandbox_plugins

cli = "made-up"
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
assert runtime_command_tools(cli) == {"run"}
assert any(
    "('made-up', 'run')" in text for text in vars(command_sql).values() if isinstance(text, str)
)
assert [row.support for row in event_capabilities([cli])] == ["reported"]
assert cli in SNAPSHOT_RUNTIMES
assert cli in INCLUSIVE_INPUT_RUNTIMES and cli not in DISJOINT_INPUT_RUNTIMES
assert _numbers_to_count({"runtime_id": cli, "latest_native_turn_no": 3}).latest == 3
assert "MADE_" in RESERVED_PREFIXES and "MADE_API_KEY" in INFERENCE_NAMES
"""


def test_a_made_up_cli_needs_only_its_catalog_entry_outside_the_host() -> None:
    """The control plane and the shared rules take every fact of a new CLI from its entry."""
    result = subprocess.run(
        [sys.executable, "-c", _MADE_UP], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
