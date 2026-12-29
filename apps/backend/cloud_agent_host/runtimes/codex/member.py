"""A Codex member's private home, its launch steps, and recovery of a native Fork."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, override

from cloud_agent_host.container.chat_sandbox import CHAT_STATE_DIR
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.member_setup.member_homes import (
    PRIVATE_MEMBER_HOME_PROLOGUE,
    member_state_dir,
)
from cloud_agent_host.runtimes.codex.mcp import install_mcp_policy
from cloud_agent_host.runtimes.codex.moved_connection import clean_history_step, name_connection
from cloud_agent_host.runtimes.codex.plugins import install_codex_plugins
from cloud_agent_host.runtimes.member_launch import MemberLaunch

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.drivers import DialectRuntime
    from cloud_agent_host.launch.facet import PrepareContext
    from cloud_agent_host.launch.runtime import RuntimeFacet
    from cloud_agent_host.member_setup.member_preparation import MemberPreparation
    from cloud_agent_host.resident_transport import ResidentLaunch, ResidentTransport
    from cloud_agent_shared.fork_prompt import ForkPrompt
    from cloud_agent_shared.interrupted_runs import NumberedTurns

#: What the rollout inventory's exec may hold of stdout: 4,096 children at the longest id
#: it accepts, with room to spare.
INVENTORY_MAX_BYTES = 2 * 1024 * 1024


class CodexMember(MemberLaunch):
    """Codex's steps: its private home, MCP relay policy, plugins, instructions and Fork."""

    marks_tool_calls = True

    @override
    def member_state_argv(
        self, manager: ChatSandboxManager, launch: ResidentLaunch, state_dir: str
    ) -> tuple[str, ...]:
        script = (
            'set -eu; source="$1"; target="$2"; trusted="$3"; '
            'marker="$target/.freeinference-member-state-v1"; '
            + PRIVATE_MEMBER_HOME_PROLOGUE
            + 'if test ! -e "$marker"; then '
            '  if test -f "$source/config.toml"; then '
            '    cp -- "$source/config.toml" "$target/config.toml"; '
            "  fi; "
            '  mkdir -p -- "$target/tmp" "$target/.tmp"; : > "$marker"; '
            "fi; " + name_connection(launch)
        )
        trusted = str(manager.backend.uid)
        return (
            "/bin/sh",
            "-c",
            script,
            "sh",
            CHAT_STATE_DIR,
            state_dir,
            trusted,
            launch.inference_source,
        )

    @override
    def prepare_history(
        self,
        manager: ChatSandboxManager,
        launch: ResidentLaunch,
        state_dir: str,
        batch: MemberPreparation,
    ) -> None:
        if launch.native_session_id and not launch.only_forks:
            batch.add(
                clean_history_step(launch.inference_source, state_dir),
                user_uid=MEMBER_UID_BASE + launch.slot_id,
                user_gid=manager.backend.gid,
            )

    @override
    def install_helpers(self, context: PrepareContext, runtime: RuntimeFacet) -> None:
        super().install_helpers(context, runtime)
        if runtime.mcp_server_ids:
            install_mcp_policy(context.commands, context.spec, runtime.mcp_base_url)

    @override
    def install_plugins(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        state_dir: str,
        env: dict[str, str],
    ) -> dict[str, str]:
        install_codex_plugins(
            manager,
            spec,
            launch.plugins,
            state_dir=state_dir,
            env=env,
            slot_id=launch.slot_id,
        )
        return {}

    @override
    def place_instructions(
        self, argv: list[str], env: dict[str, str], instructions: str
    ) -> tuple[list[str], dict[str, str]]:
        """The ``developer_instructions`` key; a JSON string is a TOML basic string."""
        at = argv.index("app-server")
        option = ["-c", f"developer_instructions={json.dumps(instructions)}"]
        return [*argv[:at], *option, *argv[at:]], env

    @override
    def fork_baseline(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        source_id: str,
    ) -> set[str] | None:
        return fork_children(manager, spec, launch, source_id=source_id)

    @override
    def recover_preparing_fork(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        journal: dict[str, object],
        source_id: str,
    ) -> tuple[set[str], str]:
        baseline = journal_baseline(journal)
        return baseline, recover_fork(manager, spec, launch, source_id=source_id, baseline=baseline)

    @override
    def fork_child(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        source: ResidentTransport[DialectRuntime],
        *,
        operation_id: str,
        source_id: str,
        source_native_turn_no: int,
        numbered: NumberedTurns | None,
        prompt: ForkPrompt | None,
        baseline: set[str] | None,
    ) -> str:
        try:
            return super().fork_child(
                manager,
                spec,
                source,
                operation_id=operation_id,
                source_id=source_id,
                source_native_turn_no=source_native_turn_no,
                numbered=numbered,
                prompt=prompt,
                baseline=baseline,
            )
        except Exception:
            if baseline is None:
                raise
            # Codex writes the child rollout before returning the RPC, so a severed answer
            # is recoverable when exactly one new child points at this source. Zero may mean
            # it is not visible yet: stay PREPARING for the idempotent HTTP retry.
            recovered = new_fork_children(
                manager, spec, source.launch, source_id=source_id, baseline=baseline
            )
            if len(recovered) != 1:
                raise
            return next(iter(recovered))


def recover_fork(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    source_launch: ResidentLaunch,
    *,
    source_id: str,
    baseline: set[str],
) -> str:
    """The one child a preparing journal's lost ``thread/fork`` left, or an error."""
    recovered = new_fork_children(
        manager, spec, source_launch, source_id=source_id, baseline=baseline
    )
    if len(recovered) != 1:
        detail = "no child is visible" if not recovered else "multiple children are visible"
        raise DriverError(f"Codex native fork preparing journal is ambiguous: {detail}")
    return next(iter(recovered))


def new_fork_children(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    source_launch: ResidentLaunch,
    *,
    source_id: str,
    baseline: set[str],
) -> set[str]:
    """Children of ``source_id`` that were not there at ``baseline``."""
    return fork_children(manager, spec, source_launch, source_id=source_id) - baseline


def fork_children(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    source_launch: ResidentLaunch,
    *,
    source_id: str,
) -> set[str]:
    """Read bounded Codex rollout metadata for crash-safe fork recovery."""
    script = """
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1]) / "sessions"
source_id = sys.argv[2]
children = set()
seen = 0
if root.is_dir():
    for path in root.rglob("*.jsonl"):
        seen += 1
        if seen > 100000:
            raise SystemExit(42)
        try:
            with path.open("r", encoding="utf-8") as handle:
                first = handle.readline(1_000_001)
            if len(first) > 1_000_000:
                raise SystemExit(43)
            item = json.loads(first)
        except (OSError, ValueError, RecursionError):
            continue
        payload = item.get("payload") if isinstance(item, dict) else None
        if not isinstance(payload, dict) or payload.get("forked_from_id") != source_id:
            continue
        child_id = payload.get("session_id") or payload.get("id")
        if isinstance(child_id, str) and child_id and len(child_id) <= 256:
            children.add(child_id)
        if len(children) > 4096:
            raise SystemExit(44)
print(json.dumps(sorted(children), separators=(",", ":")))
"""
    result = manager.exec_capture(
        spec,
        ["python3", "-I", "-c", script, member_state_dir(source_launch), source_id],
        workdir="/",
        timeout_s=30,
        user_uid=MEMBER_UID_BASE + source_launch.slot_id,
        user_gid=manager.backend.gid,
        max_stdout_bytes=INVENTORY_MAX_BYTES,
    )
    if result.returncode != 0:
        raise DriverError(
            "Codex fork recovery inventory failed: "
            + result.stderr.decode("utf-8", "replace")[-300:]
        )
    try:
        value = load_guest_json(result.stdout.decode("utf-8"))
    except ValueError as exc:
        raise DriverError("Codex fork recovery inventory returned invalid JSON") from exc
    return _child_ids(value, "Codex fork recovery inventory has an invalid shape")


def _child_ids(value: object, invalid: str) -> set[str]:
    if (
        not isinstance(value, list)
        or len(value) > 4096
        or any(not isinstance(item, str) or not item or len(item) > 256 for item in value)
    ):
        raise DriverError(invalid)
    return set(value)


def journal_baseline(journal: dict[str, object]) -> set[str]:
    """The children a preparing journal saw before its ``thread/fork`` was sent."""
    return _child_ids(
        journal.get("source_child_session_ids"),
        "Codex native fork journal has no valid recovery baseline",
    )


LAUNCH = CodexMember()
