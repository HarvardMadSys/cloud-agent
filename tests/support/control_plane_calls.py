"""One request for each call that the control plane sends to a host's Sandbox Manager."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tests.support.deletions import ABSENT, DELETION, DISCARD, PACKED, PART, DeletionSteps
from tests.support.session_requests import IDENTITY, RUNNING, SENT_FORK
from tests.support.sign_ins import SIGN_IN
from tests.support.workspace_manager import BASE, CHAT, SHELL, asks

from cloud_agent_shared.contract.manager_deletion import (
    ABORT_DELETION,
    DELETE_ARCHIVED,
    DISCARD_ABSENT,
    DISCARD_SANDBOX,
    PREPARE_ARCHIVE,
    READ_SANDBOX,
    SEND_ARCHIVE,
    SandboxAbsentDiscardRequest,
    SandboxArchiveCommitRequest,
    SandboxArchiveDiscardRequest,
    SandboxArchivePartRequest,
    SandboxArchivePrepareRequest,
    SandboxArchiveUploadRequest,
)
from cloud_agent_shared.contract.manager_environment import (
    APPLY_SSH_ACCESS,
    PREPARE_ENVIRONMENT,
    READ_PREPARATION,
    EnvironmentPrepareRequest,
    EnvironmentStatusRequest,
    SshAccessRequest,
)
from cloud_agent_shared.contract.manager_files import (
    COMPARE_FILES,
    DOWNLOAD_WORKSPACE,
    LIST_IMAGES,
    OPEN_IMAGE,
    OPEN_PATH,
    READ_BASE_FILE,
    READ_BYTES,
    READ_GIT,
    RESTORE_FILES,
    SAVE_FILE,
    ArtifactImagesRequest,
    FileWriteRequest,
    GitFileRequest,
    GitRequest,
    RestoreRequest,
    WorkspaceFileRequest,
    WorkspacePathRequest,
)
from cloud_agent_shared.contract.manager_host import READ_INVENTORY, InventoryRequest
from cloud_agent_shared.contract.manager_members import RESIDENCY_LOST, SharedResidencyLostRequest
from cloud_agent_shared.contract.manager_sessions import (
    ANSWER_QUESTION,
    END_FORK,
    FORK_SESSION,
    GIVE_INPUT,
    READ_QUESTIONS,
    REGISTER_GROUP,
    STOP_TURN,
    SharedForkEndRequest,
    SharedForkRequest,
    SharedInputRequest,
    SharedQuestionAnswerRequest,
    SharedQuestionsRequest,
    SharedStopTurnRequest,
)
from cloud_agent_shared.contract.manager_terminals import (
    CANCEL_SIGN_IN,
    CLOSE_TERMINAL,
    FOLLOW_SIGN_IN,
    FOLLOW_TERMINAL,
    HARVEST_SIGN_IN,
    LIST_TERMINALS,
    OPEN_TERMINAL,
    READ_TERMINAL_OUTPUT,
    RESIZE_TERMINAL,
    RESUME_TERMINALS,
    START_SIGN_IN,
    SUSPEND_TERMINALS,
    TAKE_NEW_SIGN_IN,
    TYPE_INTO_SIGN_IN,
    TYPE_INTO_TERMINAL,
    EphemeralSignInCreateRequest,
    SharedNewSignInRequest,
    TerminalCoordinationRequest,
    TerminalCreateRequest,
    TerminalFollowRequest,
    TerminalInputRequest,
    TerminalResizeRequest,
)
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.sandbox_manager_wire import SharedGroupIdentity
from cloud_agent_shared.ssh_access import SshAccess

if TYPE_CHECKING:
    from tests.support.workspace_manager import Send, WorkspaceManager

    from cloud_agent_shared.contract.call import Call

POINT = "0123456789abcdef"
#: A value for each name that a path has.
PATH_VALUES = {
    "workspace_id": CHAT,
    "thread_id": CHAT,
    "point": POINT,
    "terminal_id": SHELL,
    "session_id": SIGN_IN,
}
_README = WorkspaceFileRequest(path="README.md")
_TURN = TerminalCoordinationRequest(job_id="ajob_1")
_ENVIRONMENT = BoundEnvironment(binding_id="bind", start_script="make serve")

#: Each is granted by a ``WorkspaceManager`` that was filled.
SENT: dict[Call[Any, Any], Send] = {
    OPEN_PATH: asks(OPEN_PATH, WorkspacePathRequest(path="README.md", editing=True)),
    OPEN_IMAGE: asks(OPEN_IMAGE, WorkspaceFileRequest(path=".cloud-agent-artifacts/plot.png")),
    READ_BYTES: asks(READ_BYTES, _README),
    LIST_IMAGES: asks(LIST_IMAGES, ArtifactImagesRequest(since=1)),
    SAVE_FILE: asks(SAVE_FILE, FileWriteRequest(content="ä"), in_query=_README),
    COMPARE_FILES: asks(COMPARE_FILES, point=POINT),
    RESTORE_FILES: asks(
        RESTORE_FILES, RestoreRequest(request_id="restore-1", asked_at=5), point=POINT
    ),
    READ_GIT: asks(READ_GIT, GitRequest(base_sha=BASE)),
    READ_BASE_FILE: asks(READ_BASE_FILE, GitFileRequest(path="README.md", base_sha=BASE)),
    DOWNLOAD_WORKSPACE: asks(DOWNLOAD_WORKSPACE),
    PREPARE_ENVIRONMENT: asks(
        PREPARE_ENVIRONMENT, EnvironmentPrepareRequest(environment=_ENVIRONMENT)
    ),
    READ_PREPARATION: asks(READ_PREPARATION, EnvironmentStatusRequest(binding_id="bind")),
    APPLY_SSH_ACCESS: asks(APPLY_SSH_ACCESS, SshAccessRequest(access=SshAccess(revision=3))),
    OPEN_TERMINAL: asks(OPEN_TERMINAL, TerminalCreateRequest(rows=24, cols=80)),
    LIST_TERMINALS: asks(LIST_TERMINALS),
    FOLLOW_TERMINAL: asks(FOLLOW_TERMINAL, TerminalFollowRequest(after=0), terminal_id=SHELL),
    TYPE_INTO_TERMINAL: asks(
        TYPE_INTO_TERMINAL, TerminalInputRequest(data="bHM="), terminal_id=SHELL
    ),
    RESIZE_TERMINAL: asks(
        RESIZE_TERMINAL, TerminalResizeRequest(rows=40, cols=120), terminal_id=SHELL
    ),
    READ_TERMINAL_OUTPUT: asks(READ_TERMINAL_OUTPUT, terminal_id=SHELL),
    CLOSE_TERMINAL: asks(CLOSE_TERMINAL, terminal_id=SHELL),
    SUSPEND_TERMINALS: asks(SUSPEND_TERMINALS, _TURN),
    RESUME_TERMINALS: asks(RESUME_TERMINALS, _TURN),
    START_SIGN_IN: asks(START_SIGN_IN, EphemeralSignInCreateRequest(runtime_id="grok")),
    FOLLOW_SIGN_IN: asks(FOLLOW_SIGN_IN, TerminalFollowRequest(after=0), session_id=SIGN_IN),
    TYPE_INTO_SIGN_IN: asks(
        TYPE_INTO_SIGN_IN, TerminalInputRequest(data="bHM="), session_id=SIGN_IN
    ),
    HARVEST_SIGN_IN: asks(HARVEST_SIGN_IN, session_id=SIGN_IN),
    CANCEL_SIGN_IN: asks(CANCEL_SIGN_IN, session_id=SIGN_IN),
    TAKE_NEW_SIGN_IN: asks(
        TAKE_NEW_SIGN_IN, SharedNewSignInRequest(runtime_id="codex", slot_id=2), thread_id=CHAT
    ),
    READ_INVENTORY: asks(READ_INVENTORY, InventoryRequest()),
    READ_SANDBOX: asks(READ_SANDBOX, thread_id=CHAT),
    PREPARE_ARCHIVE: asks(
        PREPARE_ARCHIVE, SandboxArchivePrepareRequest(**DELETION), thread_id=CHAT
    ),
    SEND_ARCHIVE: asks(
        SEND_ARCHIVE,
        SandboxArchiveUploadRequest(
            **DELETION, **PACKED, upload_id="upload-1", parts=[SandboxArchivePartRequest(**PART)]
        ),
        thread_id=CHAT,
    ),
    DELETE_ARCHIVED: asks(
        DELETE_ARCHIVED, SandboxArchiveCommitRequest(**DELETION, **PACKED), thread_id=CHAT
    ),
    ABORT_DELETION: asks(ABORT_DELETION, SandboxArchivePrepareRequest(**DELETION), thread_id=CHAT),
    DISCARD_SANDBOX: asks(DISCARD_SANDBOX, SandboxArchiveDiscardRequest(**DISCARD), thread_id=CHAT),
    DISCARD_ABSENT: asks(DISCARD_ABSENT, SandboxAbsentDiscardRequest(**ABSENT), thread_id=CHAT),
    REGISTER_GROUP: asks(REGISTER_GROUP, SharedGroupIdentity.model_construct(**IDENTITY)),
    RESIDENCY_LOST: asks(RESIDENCY_LOST, SharedResidencyLostRequest(generation=7)),
    STOP_TURN: asks(STOP_TURN, SharedStopTurnRequest(owner=RUNNING)),
    GIVE_INPUT: asks(
        GIVE_INPUT, SharedInputRequest(owner=RUNNING, message_id="msg-1", text="Now „this“.")
    ),
    READ_QUESTIONS: asks(READ_QUESTIONS, SharedQuestionsRequest(owner=RUNNING)),
    ANSWER_QUESTION: asks(
        ANSWER_QUESTION,
        SharedQuestionAnswerRequest(
            owner=RUNNING, request_id="request-one", answers={"approach": ["First", "Grün"]}
        ),
    ),
    FORK_SESSION: asks(FORK_SESSION, SharedForkRequest.model_construct(**SENT_FORK)),
    END_FORK: asks(
        END_FORK, SharedForkEndRequest(operation_id="fork-1", target_thread_id="athr_child")
    ),
}


async def make_ready(manager: WorkspaceManager, call: Call[Any, Any]) -> None:
    """Give ``manager`` the terminal or the sign-in that ``call`` is about.

    One that is followed or harvested has ended.
    """
    if "{terminal_id}" in call.path or call in (SUSPEND_TERMINALS, RESUME_TERMINALS):
        await SENT[OPEN_TERMINAL](manager.wire.client)
    if "{session_id}" in call.path:
        await SENT[START_SIGN_IN](manager.wire.client)
    if call is FOLLOW_TERMINAL:
        await manager.shell_ends()
    if call in (FOLLOW_SIGN_IN, HARVEST_SIGN_IN):
        manager.login_ends()
    if "/admin-delete/" in call.path:
        manager.context.deletion_backup = DeletionSteps()  # type: ignore[assignment]
    manager.wire.exchanges.clear()
