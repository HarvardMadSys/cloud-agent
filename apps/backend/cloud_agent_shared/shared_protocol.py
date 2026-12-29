"""Protocol constants the control plane and the shared-sandbox runners both use."""

from __future__ import annotations

import hashlib

from cloud_agent_shared.runtime_catalog import RUNTIME_CATALOG

#: Advertised by a replica that proved the shared-live contract from its own
#: facts: its container backend, sandbox manager, image labels and pins, slots
#: and drivers.
SHARED_SANDBOX_CAPABILITY = "shared-sandbox-v1"
#: What a sandbox manager answers, with a 401, to a caller without its credential.
SANDBOX_MANAGER_REFUSAL = "invalid sandbox manager credential"
#: Advertised once per runtime whose running turn can take a message.
MID_TURN_INPUT_CAPABILITY_PREFIX = "mid-turn-input-v1:"
#: Advertised by a host that puts its own ``claude-session-fork`` into a chat's container
#: before a fork, so the one of the container's image does not matter.
FORK_HELPER_CAPABILITY = "fork-helper-v1"
#: Advertised by a host that can give a forked chat a sandbox of its own, with a copy of the files.
WORKSPACE_COPY_CAPABILITY = "workspace-copy-v1"
#: Advertised by a host that refuses the repositories named as ``closed`` in a request for files or
#: Git views, also in a folder that was renamed. Any other host would serve some of them.
CLOSED_REPOSITORIES_CAPABILITY = "closed-repositories-v2"
#: Advertised by a host whose restore of a chat's files first ends what a lost run left running.
#: Any other host would let that go on writing into the restored files.
LOST_RUN_CLEANUP_CAPABILITY = "lost-run-cleanup-v1"
#: How a sandbox manager refuses to restore files, with a 409, while a run that may write to them
#: has not ended there.
RUNS_NOT_ENDED = "this waits for the workspace's runs to end"
#: How long a host may take to give a forked chat its own files. It begins no step after that.
FORK_FILES_S = 300.0
#: How much longer the control plane waits: the step that was running may still end, and a failed
#: copy is removed.
FORK_FILES_MARGIN_S = 120.0
#: A binding to a tool the platform serves, not a connection the owner made. A
#: host with no MCP relay runs the turn without these.
PLATFORM_MCP_SERVER_PREFIX = ":platform:"
#: Why a host hands a turn back while its disk has no room for the chat's final archive.
DISK_FULL_RELEASE_REASON = "sandbox_disk_full"
#: Why a host hands a turn back whose sandbox manager was not there to serve it.
SANDBOX_MANAGER_UNAVAILABLE = "sandbox_manager_unavailable"
#: Why it hands back one whose request the control plane never answered.
CONTROL_PLANE_UNAVAILABLE = "control_plane_unavailable"
#: One whose installation snapshot was asked for and never answered.
SNAPSHOT_LOAD_UNANSWERED = "sandbox_manager_timeout"
#: One whose sandbox had no process left. The hand-back makes room.
SANDBOX_OUT_OF_PROCESSES = "sandbox_out_of_processes"
#: One whose sandbox did not start, or ended before the prompt was sent.
SANDBOX_STOPPED = "sandbox_stopped"
#: An MCP credential of a chat's resident process, which the relay resolves to
#: whichever of the chat's turns is running. The relay opens for no other.
RESIDENCY_MCP_CREDENTIAL_PREFIX = "amr."


def chat_container_name(thread_id: str, sandbox_id: str) -> str:
    """The name of a sandbox's container, from the sandbox and the chat it was made for."""
    digest = hashlib.sha256(f"{thread_id}\0{sandbox_id}".encode()).hexdigest()[:32]
    return f"freeinference-chat-{digest}"


def environment_run_ids(run_id: str) -> tuple[str, str]:
    """The chat and sandbox ids that the disposable container of an environment run is made for."""
    return f"athr_env_{run_id}", f"aenv_{run_id}"


def is_residency_mcp_credential(credential: str) -> bool:
    """Whether ``credential`` serves every turn of one residency, not one attempt."""
    return credential.startswith(RESIDENCY_MCP_CREDENTIAL_PREFIX)


#: The placeholder a resident process holds for the GitHub relay, which alone
#: exchanges it, on every request, while one of the chat's turns is running.
RESIDENCY_GITHUB_CREDENTIAL_PREFIX = "agh."


def is_residency_github_credential(credential: str) -> bool:
    """Whether ``credential`` is a residency's GitHub relay placeholder."""
    return credential.startswith(RESIDENCY_GITHUB_CREDENTIAL_PREFIX)


#: The same for the model relay, on a connection whose key stays in the control
#: plane.
RESIDENCY_MODEL_CREDENTIAL_PREFIX = "amd."


def is_residency_model_credential(credential: str) -> bool:
    """Whether ``credential`` is a residency's model relay placeholder."""
    return credential.startswith(RESIDENCY_MODEL_CREDENTIAL_PREFIX)


def mid_turn_input_capability(runtime_id: str) -> str:
    """The capability a host advertises when it can steer ``runtime_id``."""
    return f"{MID_TURN_INPUT_CAPABILITY_PREFIX}{runtime_id}"


#: Marks where a turn took a message its owner sent into it. The control plane
#: moves the waiting message (``pending_message_id``) into the transcript when
#: it stores the event.
USER_MESSAGE_EVENT = "user_message"

#: Why a running turn cannot take a message, which stays waiting for the next
#: turn. The turn is over, or was never this one.
INPUT_TURN_ENDED = "turn_ended"
#: This runtime's driver cannot take mid-turn input.
INPUT_UNSUPPORTED = "unsupported"
#: The CLI process could not be written to.
INPUT_PROCESS_GONE = "process_gone"
#: The CLI answered with a refusal the platform has no better word for.
INPUT_REFUSED = "refused"
#: The host that runs the turn could not be reached.
INPUT_UNREACHABLE = "unreachable"
INPUT_REFUSALS = frozenset(
    {
        INPUT_TURN_ENDED,
        INPUT_UNSUPPORTED,
        INPUT_PROCESS_GONE,
        INPUT_REFUSED,
        INPUT_UNREACHABLE,
    }
)

#: How many turns at once a host may be asked for: a fork's sibling runs beside
#: its parent, and 128 is a typo guard.
HOST_CONCURRENCY_MIN_SLOTS = 2
HOST_CONCURRENCY_MAX_SLOTS = 128
#: The control plane refuses a heartbeat holding a longer ``launch_error``, so
#: the host trims to it.
HOST_LAUNCH_ERROR_MAX_CHARS = 500
#: The largest body any host request may carry; a heartbeat is fitted into it.
HOST_REQUEST_BODY_MAX_BYTES = 8 * 1024 * 1024
#: How long a host waits for the answer to a claim. It drops a later one, so the control
#: plane returns a claim to the queue that it cannot hand over well within this.
CLAIM_REQUEST_TIMEOUT_S = 30.0
#: The most retained groups one heartbeat may list; the rest go on later beats.
HEARTBEAT_RETAINED_MAX_ITEMS = 4096
#: The longest reason a released activation may carry; the host trims to it.
ABANDON_DETAIL_MAX_CHARS = 1000
#: The most versions one runtime's menu may list; the host leaves the least
#: needed off.
HOST_VERSION_MENU_MAX_ITEMS = 64
SHARED_DEPLOYMENT_CAPABILITY_PREFIX = "shared-sandbox-deployment:"
#: The ``sampler_version`` of a retained member turn, whose container-level
#: figures are refused.
SHARED_MEMBER_ACCOUNTING_VERSION = "shared-member-v1"
#: The version of each CLI in the sandbox image. To change one, change the CLI's
#: ``image_version`` in the catalog and the image's build argument together.
SHARED_SANDBOX_RUNTIME_PINS = {
    entry.name: entry.image_version for entry in RUNTIME_CATALOG if entry.image_version
}
#: The helper that forks a native Claude session. A host replaces the image's by its own
#: (``FORK_HELPER_CAPABILITY``), so a change of the script alone keeps its version. Asked for
#: only before a replica creates a group, so a host keeps serving its groups while a new
#: version rolls forward.
FORK_HELPER = "claude-session-fork"
SHARED_SANDBOX_HELPER_PINS = {
    "claude-agent-sdk": "0.2.148",
    FORK_HELPER: "3",
    "http-agent-live-bridge": "5",
    "guest-observer": "2",
    "member-window": "2",
    "tool-mark": "1",
}


def shared_deployment_capability(deployment_sha: str) -> str:
    """Return the host-ready fence for one exact deployed commit."""
    normalized = deployment_sha.strip()
    if not normalized:
        raise ValueError("deployment SHA must not be empty")
    return f"{SHARED_DEPLOYMENT_CAPABILITY_PREFIX}{normalized}"


def has_shared_deployment_capability(
    capabilities: object,
    *,
    expected_deployment_sha: str | None = None,
) -> bool:
    """Whether one replica proved a completed deployment, at the exact SHA when configured."""
    if not isinstance(capabilities, list):
        return False
    expected = (expected_deployment_sha or "").strip()
    if expected:
        return shared_deployment_capability(expected) in capabilities
    return any(
        isinstance(capability, str)
        and capability.startswith(SHARED_DEPLOYMENT_CAPABILITY_PREFIX)
        and len(capability) > len(SHARED_DEPLOYMENT_CAPABILITY_PREFIX)
        for capability in capabilities
    )
