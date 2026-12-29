"""What a turn asks its Sandbox Manager to start: a member's group, and the agent's CLI in it."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from tests.support.manager_members import MemberSupervisor
from tests.support.sandbox_manager_stand_ins import session_descriptor

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.resident_transport import ResidentLaunch
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentVariable
from cloud_agent_shared.environment_snapshots import snapshot_object_key
from cloud_agent_shared.kept_logins import KeptLogin, encode_login, login_digest
from cloud_agent_shared.sandbox_mcp import SandboxMcpServer

if TYPE_CHECKING:
    from cloud_agent_shared.trajectory.stages import StageLog

SPEC = ChatSandboxSpec(
    thread_id="athr_source",
    sandbox_id="asbx_shared",
    generation=3,
    runtime_id="claude-code",
    runtime_version="2.1.220",
    sandbox_image_digest="sha256:image",
    memory_limit="6g",
    cpu_limit="3",
    disk_limit_mib=16384,
    stop_timeout_s=20,
    resident_slot_capacity=8,
)
MEMBER = {
    "thread_id": "athr_source",
    "native_session_id": "native-source",
    "context_status": "live",
    "activation_generation": 3,
    "process_generation": 2,
    "residency_generation": 7,
    "resident_state": "live",
    "resident_slot_id": 0,
    "last_settled_job_id": "ajob_source",
}
PROFILING = {"call_id": "call-1", "run_id": "run-1", "attempt": 1}
#: The checkpoint of a moved group, with a field that this build does not know.
CHECKPOINT = {
    "checkpoint_id": "c" * 32,
    "object_key": "cloud-agent/sandbox/v2/key.oci.tar",
    "version_id": "version-1",
    "sha256": "a" * 64,
    "size_bytes": 1024,
    "base_image": f"ghcr.io/example/sandbox@sha256:{'b' * 64}",
    "format_version": 1,
    "added_later": "yes",
}
SNAPSHOT = {
    "snapshot_id": "5" * 32,
    "owner": "d" * 64,
    "object_key": snapshot_object_key("d" * 64, "5" * 32),
    "version_id": None,
    "sha256": "a" * 64,
    "size_bytes": 2048,
    "base_image": f"ghcr.io/example/sandbox@sha256:{'b' * 64}",
    "source_sha": "e" * 40,
    "lockfiles": {"uv.lock": "f" * 40},
    "built_at": "2026-12-01T00:00:00Z",
}

#: A launch with every capability that a member on a provided connection can have.
LAUNCH = ResidentLaunch(
    thread_id="athr_source",
    runtime_id="claude-code",
    runtime_version="2.1.220",
    native_session_id="native-source",
    model="glm-5.1",
    reasoning_effort="high",
    credential="owner-key",
    mcp_server_ids=("deepwiki",),
    mcp_base_url="http://agent-mcp:8000",
    mcp_credential="mcp-key",
    sandbox_mcp_servers=(
        SandboxMcpServer(
            alias="docs",
            command="npx",
            args=("-y", "docs-mcp"),
            env={"DOCS_KEY": "secret://DOCS_KEY"},
            secret_env={"DOCS_KEY": "docs-key-value"},
        ),
    ),
    slot_id=2,
    residency_generation=7,
    github_credential="github-key",
    github_repo="owner/repo",
    github_repositories=(("repo", "owner/repo"), ("lib", "owner/lib")),
    git_author_name="Owner “O”",
    git_author_email="owner@example.com",
    git_coauthor="Agent <agent@example.com>",
    environment=BoundEnvironment(
        binding_id="binding-1",
        environment_id="env-1",
        revision=4,
        variables=[EnvironmentVariable(name="TOKEN", value="variable-value")],
        previous_secrets={"TOKEN": "previous-value"},
    ),
    inference_base_url="https://gateway.example/v1",
    inference_protocol="chat_completions",
    inference_source="mconn_" + "0" * 32 + "@1",
    inference_client_protocol="anthropic_messages",
    inference_local_token="a" * 64,
    inference_context_length=200_000,
)
PLUGIN_LAUNCH = replace(
    LAUNCH, plugins=({"plugin": "review@fixture", "marketplace": "owner/marketplace"},)
)
_LOGIN = b'{"tokens":"login"}'
#: A launch on its owner's own sign-in, which the deployment keeps.
SIGNED_IN_LAUNCH = ResidentLaunch(
    thread_id="athr_source",
    runtime_id="codex",
    runtime_version=None,
    native_session_id=None,
    model="gpt-5.1",
    reasoning_effort=None,
    credential="",
    inference_base_url="https://chatgpt.com",
    inference_protocol="responses",
    inference_source="sub_codex@1",
    inference_subscription="1",
    kept_login=KeptLogin(
        runtime="codex",
        state="kept",
        content=encode_login(_LOGIN),
        digest=login_digest(_LOGIN),
        signed_in_at=1_700_000_000,
    ),
    keeps_sign_in=True,
)


class StageClock:
    """Noon when a log of stages begins, and a quarter of a second more each time it is asked."""

    def __init__(self) -> None:
        self._asked = -1

    def time(self) -> float:
        return 1798545600.0

    def monotonic_ns(self) -> int:
        self._asked += 1
        return self._asked * 250_000_000


class StartingSupervisor(MemberSupervisor):
    """A supervisor that starts what it is asked to, and keeps each request whole.

    Each start has stages of its own, which end as the start does.
    """

    def acquire(
        self, spec: ChatSandboxSpec, *, thread_id: str, stages: StageLog, **asked: Any
    ) -> Any:
        """Lease the member as the parent does, once the step may succeed."""
        with stages.stage("network_ensure"), stages.stage("guest_network_read"):
            self._step("acquire", thread_id, spec, asked)
        granted = {name: value for name, value in asked.items() if name != "wait_until"}
        lease = super().acquire(spec, thread_id=thread_id, **granted)
        self.calls.pop()
        return lease

    def ensure_resident(
        self,
        thread_id: str,
        token: str,
        launch: ResidentLaunch,
        profiling: Any = None,
        *,
        borrow_only: bool = False,
        stages: StageLog,
    ) -> Any:
        """The member's process, which only this launch may use."""
        with stages.stage("cli_spawn"):
            self._step("resident", thread_id, token, launch, profiling, borrow_only)
        return session_descriptor(thread_id)

    def borrowed_secrets(self, _thread_id: str, _token: str) -> dict[str, str]:
        """What a turn masks for the live process that it borrows."""
        return {"credential": "held-key"}
