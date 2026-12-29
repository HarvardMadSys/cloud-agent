"""One request for each call that the control plane sends to a host's Sandbox Manager."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tests.support.workspace_manager import BASE, asks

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

if TYPE_CHECKING:
    from tests.support.workspace_manager import Send

    from cloud_agent_shared.contract.call import Call

#: A value for each name that a path has, besides the chat's.
POINT = "0123456789abcdef"
_README = WorkspaceFileRequest(path="README.md")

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
}
