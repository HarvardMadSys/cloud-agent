"""The sandbox manager's route table, frozen from before its routers were split out."""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from tests.support.process_backend import ProcessBackend

from cloud_agent_host.sandbox_manager import create_app

_ANY = "dict[str, typing.Any]"


def _answer(name: str) -> str:
    """How the table names an answer type of the shared contract."""
    return f"<class 'cloud_agent_shared.contract.{name}'>"


#: (method, path, handler, response model, body model, query parameters), in
#: the order the closure registered them.
ROUTES: tuple[tuple[str, str, str, str, str | None, tuple[str, ...]], ...] = (
    (
        "POST",
        "/sandbox-incidents/confirm",
        "confirm_incidents",
        _answer("manager_host.IncidentsForgotten"),
        "IncidentsStored",
        (),
    ),
    (
        "POST",
        "/profiling-policy",
        "profiling_policy",
        _answer("manager_host.AppliedProfilingPolicy"),
        "ProfilingPolicyPush",
        (),
    ),
    (
        "POST",
        "/host-settings",
        "host_settings",
        _answer("manager_host.AppliedHostSettings"),
        "HostSettingsPush",
        (),
    ),
    (
        "POST",
        "/sandbox-archive-settings",
        "sandbox_archive_settings",
        _answer("manager_host.ArchiveStatus"),
        "ArchiveSettingsPush",
        (),
    ),
    ("GET", "/health", "health", _ANY, None, ()),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/acquire",
        "acquire_shared_chat_sandbox",
        _answer("manager_start.MemberLease"),
        "SharedSandboxAcquireRequest",
        (),
    ),
    (
        "POST",
        "/environment-snapshots/capture",
        "capture_installation_snapshot",
        _answer("manager_snapshots.EnvironmentSnapshotReceipt"),
        "EnvironmentSnapshotCaptureRequest",
        (),
    ),
    (
        "POST",
        "/environment-snapshots/images",
        "environment_snapshot_images",
        _answer("manager_snapshots.EnvironmentSnapshotImages"),
        None,
        (),
    ),
    (
        "POST",
        "/environment-snapshots/delete",
        "delete_environment_snapshots",
        _answer("manager_snapshots.EnvironmentSnapshotsDeleted"),
        "EnvironmentSnapshotDeleteRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/register",
        "register_shared_chat_sandbox",
        _answer("manager_sessions.RegisteredGroup"),
        "SharedGroupIdentity",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/archive-initial/status",
        "shared_initial_archive_status",
        _ANY,
        "SharedInitialArchiveStatusRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/archive-initial",
        "capture_shared_initial_archive",
        _ANY,
        "SharedInitialArchiveRequest",
        (),
    ),
    # Added after this list was frozen: a turn that empties the workspace installs into it again.
    (
        "POST",
        "/shared-sandboxes/{thread_id}/forget-installation",
        "forget_shared_installation",
        _answer("call.Done"),
        "SharedLeaseRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/resident",
        "ensure_shared_resident",
        _answer("manager_start.OpenResident"),
        "SharedResidentLaunchRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/turn",
        "run_shared_turn",
        "None",
        "SharedTurnRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/interrupt",
        "interrupt_shared_turn",
        _answer("call.Done"),
        "SharedLeaseRequest",
        (),
    ),
    # Added for undoing file changes.
    (
        "POST",
        "/shared-sandboxes/{thread_id}/restore-point",
        "shared_restore_point",
        _answer("manager_members.PointBeforeRun"),
        "SharedRestorePointRequest",
        (),
    ),
    # Added for the owner's Stop, which the control plane hands over itself.
    (
        "POST",
        "/shared-sandboxes/{thread_id}/stop-turn",
        "stop_shared_turn",
        _answer("manager_sessions.StoppedTurn"),
        "SharedStopTurnRequest",
        (),
    ),
    # Added for a turn that waits for its owner's sign-in.
    (
        "POST",
        "/shared-sandboxes/{thread_id}/sign-in-wait",
        "shared_sign_in_wait",
        _answer("manager_members.SignInWait"),
        "SharedLeaseRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/input",
        "inject_shared_input",
        _answer("manager_sessions.TurnTook"),
        "SharedInputRequest",
        (),
    ),
    (
        "GET",
        "/shared-sandboxes/{thread_id}/questions",
        "pending_shared_questions",
        _answer("manager_sessions.PendingQuestions"),
        None,
        ("owner",),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/questions",
        "answer_shared_question",
        _answer("manager_sessions.TurnTook"),
        "SharedQuestionAnswerRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/residency-lost",
        "shared_residency_lost",
        _answer("manager_members.MemberState"),
        "SharedResidencyLostRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/settle",
        "settle_shared_chat_sandbox",
        _answer("manager_members.MemberState"),
        "SharedSettleRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/kept-login",
        "shared_kept_login",
        _answer("manager_members.ChangedLogin"),
        "SharedKeptLoginRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/new-sign-in",
        "shared_new_sign_in",
        _answer("manager_terminals.TakenSignIn"),
        "SharedNewSignInRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/native-memories",
        "shared_native_memories",
        _answer("manager_members.NativeNotes"),
        "SharedNativeMemoriesRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/abandon",
        "abandon_shared_chat_sandbox",
        _answer("manager_members.MemberState"),
        "SharedAbandonRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/suspend-terminals",
        "suspend_terminals",
        _answer("call.Done"),
        "SharedSuspensionRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/resume-terminals",
        "resume_terminals",
        _answer("call.Done"),
        "SharedSuspensionRequest",
        (),
    ),
    (
        "GET",
        "/shared-sandboxes/{thread_id}",
        "shared_chat_sandbox_status",
        _answer("manager_members.MemberState"),
        None,
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/stop-idle",
        "stop_idle_shared_chat_sandbox",
        _answer("manager_members.MemberState"),
        "SharedIdleStopRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/unused",
        "require_unmade_sandbox",
        _answer("call.Done"),
        "SharedUnusedRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/admin-delete/prepare",
        "prepare_sandbox_archive",
        _answer("manager_deletion.PreparedArchive"),
        "SandboxArchivePrepareRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/admin-delete/upload",
        "upload_sandbox_archive",
        _answer("manager_deletion.SentParts"),
        "SandboxArchiveUploadRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/admin-delete/commit",
        "commit_sandbox_archive_deletion",
        _answer("manager_deletion.ArchivedDeletion"),
        "SandboxArchiveCommitRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/admin-delete/discard",
        "discard_sandbox_without_archive",
        _answer("manager_deletion.DiscardedSandbox"),
        "SandboxArchiveDiscardRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/admin-delete/discard-absent",
        "discard_absent_sandbox",
        _answer("manager_deletion.AbsentSandbox"),
        "SandboxAbsentDiscardRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/admin-delete/abort",
        "abort_sandbox_archive",
        _answer("manager_deletion.AbortedDeletion"),
        "SandboxArchivePrepareRequest",
        (),
    ),
    (
        "POST",
        "/shared-sandboxes/{thread_id}/fork",
        "fork_shared_chat_session",
        _answer("manager_sessions.ForkReceipt"),
        "SharedForkRequest",
        (),
    ),
    (
        "GET",
        "/sandboxes",
        "list_chat_sandboxes",
        _answer("manager_host.Inventory"),
        None,
        ("thread_id",),
    ),
    # ``editing`` was added for files between the preview's bound and a save's.
    (
        "GET",
        "/workspaces/{workspace_id}/files",
        "files",
        _answer("manager_files.FileView"),
        None,
        ("path", "editing", "closed"),
    ),
    # Added after this list was frozen: the end of a Fork that failed.
    (
        "POST",
        "/shared-sandboxes/{thread_id}/fork/end",
        "end_shared_chat_fork",
        _answer("manager_sessions.EndedFork"),
        "SharedForkEndRequest",
        (),
    ),
    # Added after this list was frozen: a turn's screenshots, and an image past
    # the text preview's bound.
    (
        "GET",
        "/workspaces/{workspace_id}/files/image",
        "file_image",
        _answer("manager_files.FileView"),
        None,
        ("path", "closed"),
    ),
    # Added after this list was frozen: a download past the preview's bound.
    (
        "GET",
        "/workspaces/{workspace_id}/files/bytes",
        "file_bytes",
        _answer("manager_files.FileView"),
        None,
        ("path", "closed"),
    ),
    # Added after this list was frozen: a changed picture as it was.
    (
        "GET",
        "/workspaces/{workspace_id}/git/file",
        "git_file",
        _answer("manager_files.BaseFile"),
        None,
        ("path", "base_sha", "mounts"),
    ),
    (
        "GET",
        "/workspaces/{workspace_id}/artifacts/images",
        "artifact_images",
        _answer("manager_files.ArtifactImages"),
        None,
        ("since", "closed"),
    ),
    (
        "PUT",
        "/workspaces/{workspace_id}/files",
        "write_file",
        _answer("manager_files.FileView"),
        "FileWriteRequest",
        ("path", "closed"),
    ),
    # Added for undoing file changes.
    (
        "GET",
        "/workspaces/{workspace_id}/history/{point}",
        "compare_history",
        _answer("manager_files.RestoreComparison"),
        None,
        (),
    ),
    (
        "POST",
        "/workspaces/{workspace_id}/history/{point}/restore",
        "restore_history",
        _answer("manager_files.RestoreOutcome"),
        "RestoreRequest",
        (),
    ),
    ("GET", "/workspaces/{workspace_id}/archive", "workspace_archive", "None", None, ()),
    (
        "GET",
        "/workspaces/{workspace_id}/environment/status",
        "environment_status",
        _answer("manager_environment.EnvironmentStatus"),
        None,
        ("binding_id",),
    ),
    (
        "POST",
        "/workspaces/{workspace_id}/environment/cancel",
        "environment_cancel",
        _answer("manager_environment.PreparationCancelled"),
        None,
        ("activation_owner",),
    ),
    (
        "POST",
        "/workspaces/{workspace_id}/environment/prepare",
        "prepare_environment",
        _answer("manager_environment.PreparedEnvironment"),
        "EnvironmentPrepareRequest",
        (),
    ),
    (
        "PUT",
        "/workspaces/{workspace_id}/ssh-access",
        "sync_ssh_access",
        _answer("manager_environment.SshAccessApplied"),
        "SshAccessRequest",
        (),
    ),
    (
        "POST",
        "/workspaces/{workspace_id}/terminals",
        "create_terminal",
        _answer("manager_terminals.OpenedTerminal"),
        "TerminalCreateRequest",
        (),
    ),
    (
        "GET",
        "/workspaces/{workspace_id}/terminals/{terminal_id}/output",
        "terminal_output",
        _answer("manager_terminals.TerminalOutput"),
        None,
        (),
    ),
    (
        "POST",
        "/workspaces/{workspace_id}/terminals/suspend",
        "suspend_terminals",
        _answer("manager_terminals.TerminalsSuspended"),
        "TerminalCoordinationRequest",
        (),
    ),
    (
        "POST",
        "/workspaces/{workspace_id}/terminals/resume",
        "resume_terminals",
        _answer("manager_terminals.TerminalsResumed"),
        "TerminalCoordinationRequest",
        (),
    ),
    (
        "GET",
        "/workspaces/{workspace_id}/terminals",
        "list_terminals",
        _answer("manager_terminals.TerminalList"),
        None,
        (),
    ),
    (
        "GET",
        "/workspaces/{workspace_id}/terminals/{terminal_id}/stream",
        "stream_terminal",
        "None",
        None,
        ("after",),
    ),
    (
        "POST",
        "/workspaces/{workspace_id}/terminals/{terminal_id}/input",
        "terminal_input",
        _answer("manager_terminals.TerminalState"),
        "TerminalInputRequest",
        (),
    ),
    (
        "POST",
        "/workspaces/{workspace_id}/terminals/{terminal_id}/resize",
        "resize_terminal",
        _answer("manager_terminals.TerminalState"),
        "TerminalResizeRequest",
        (),
    ),
    (
        "DELETE",
        "/workspaces/{workspace_id}/terminals/{terminal_id}",
        "delete_terminal",
        _answer("manager_terminals.TerminalState"),
        None,
        (),
    ),
    (
        "GET",
        "/workspaces/{workspace_id}/git",
        "git",
        _answer("manager_files.GitView"),
        None,
        ("metadata", "base_sha", "mounts", "changes_limit"),
    ),
    # Added after this list was frozen: signing in to a subscription before a task.
    (
        "POST",
        "/subscription-sign-ins",
        "create_sign_in",
        _answer("manager_terminals.StartedSignIn"),
        "EphemeralSignInCreateRequest",
        (),
    ),
    (
        "GET",
        "/subscription-sign-ins/{session_id}/stream",
        "stream_sign_in",
        "None",
        None,
        ("after",),
    ),
    (
        "POST",
        "/subscription-sign-ins/{session_id}/input",
        "sign_in_input",
        _answer("manager_terminals.TerminalState"),
        "TerminalInputRequest",
        (),
    ),
    (
        "POST",
        "/subscription-sign-ins/{session_id}/harvest",
        "harvest_sign_in",
        _answer("manager_terminals.HarvestedSignIn"),
        None,
        (),
    ),
    (
        "DELETE",
        "/subscription-sign-ins/{session_id}",
        "delete_sign_in",
        _answer("manager_terminals.ClosedSignIn"),
        None,
        (),
    ),
)


class _Supervisor:
    """Enough of a supervisor to build the app; no route here reaches it."""

    archive_policy = None
    idle_timeout_s = 30.0

    def refuse_deleted(self, _deleted) -> None:
        pass


def _app() -> Any:
    return create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="sandbox-manager-secret",
        shared_session_supervisor=_Supervisor(),  # type: ignore[arg-type]
    )


def _routes() -> list[APIRoute]:
    return [route for route in _app().routes if isinstance(route, APIRoute)]


def _body_model(route: APIRoute) -> str | None:
    if route.body_field is None:
        return None
    annotation: Any = route.body_field.field_info.annotation
    return getattr(annotation, "__name__", repr(annotation))


def _query_names(route: APIRoute) -> tuple[str, ...]:
    """The parameters that a query to ``route`` can have, those of a query model by its fields."""
    return tuple(
        name
        for param in route.dependant.query_params
        for name in getattr(param.field_info.annotation, "model_fields", (param.name,))
    )


def _served(route: APIRoute) -> tuple[str, str, str, str, str | None, tuple[str, ...]]:
    (method,) = route.methods
    return (
        method,
        route.path,
        route.name,
        str(route.response_model),
        _body_model(route),
        _query_names(route),
    )


def _pattern(path: str) -> re.Pattern[str]:
    return re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", path) + "$")


def _sample(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "sample", path)


def test_the_app_serves_exactly_the_frozen_routes() -> None:
    served = [_served(route) for route in _routes()]

    assert len(served) == len(set(served))
    assert set(served) == set(ROUTES)
    # Patterns that can match one URL keep their order: Starlette answers a wrong
    # method with the first partial match's ``Allow``.
    order = [(method, path) for method, path, *_ in served]
    frozen = [(method, path) for method, path, *_ in ROUTES]
    for index, earlier in enumerate(frozen):
        for later in frozen[index + 1 :]:
            if _pattern(earlier[1]).match(_sample(later[1])) or _pattern(later[1]).match(
                _sample(earlier[1])
            ):
                assert order.index(earlier) < order.index(later), (earlier, later)


def test_every_route_checks_the_token_before_anything_else() -> None:
    for route in _routes():
        first, *rest = route.dependant.dependencies
        assert getattr(first.call, "__name__", None) == "authenticate"
        assert [p.alias for p in first.header_params] == ["x-agent-workspace-token"]
        # The others only read a request header; none of them reaches the sandbox.
        assert {getattr(d.call, "__name__", None) for d in rest} <= {
            "_start_fence",
            "_profiling_context",
        }


@pytest.mark.asyncio
async def test_a_route_added_to_the_app_later_checks_the_token_too() -> None:
    app = _app()

    @app.get("/added-later")
    async def added_later() -> dict[str, bool]:
        return {"served": True}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        refused = await client.get("/added-later")
        served = await client.get(
            "/added-later", headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"}
        )

    assert refused.status_code == 401
    assert served.json() == {"served": True}


@pytest.mark.asyncio
async def test_a_caller_without_the_token_is_refused_on_every_route() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=_app()), base_url="http://sandbox_manager"
    ) as client:
        for method, path, *_ in ROUTES:
            url = re.sub(r"\{[^}]+\}", "athr_source", path)
            for headers in ({}, {"X-Agent-Workspace-Token": "wrong"}):
                response = await client.request(method, url, headers=headers)
                assert response.status_code == 401, (method, path, response.text)
                assert response.json() == {"detail": "invalid sandbox manager credential"}


@pytest.mark.asyncio
async def test_once_sealed_the_formerly_sync_routes_refuse_new_work() -> None:
    app = _app()
    # Shutdown's first step: every route is bound to the same context.
    health: Any = next(route for route in _routes_of(app) if route.path == "/health").endpoint
    await health.__self__._context.endpoint_calls.seal_and_wait()
    headers = {"X-Agent-Workspace-Token": "sandbox-manager-secret"}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        for method, url, body in (
            ("GET", "/health", None),
            ("POST", "/profiling-policy", {"mode": "admin", "revision": 1}),
            ("POST", "/host-settings", {}),
            ("POST", "/sandbox-incidents/confirm", {"confirmed": {}}),
            ("GET", "/workspaces/athr_source/files", None),
            ("GET", "/workspaces/athr_source/files/image?path=a.png", None),
            ("GET", "/workspaces/athr_source/files/bytes?path=a.pdf", None),
            ("GET", "/workspaces/athr_source/artifacts/images", None),
            ("PUT", "/workspaces/athr_source/files?path=a.txt", {"content": "a"}),
        ):
            response = await client.request(method, url, headers=headers, json=body)
            assert response.status_code == 503, (method, url, response.text)
            assert response.json() == {"detail": "sandbox manager is shutting down"}


def _routes_of(app: Any) -> list[APIRoute]:
    return [route for route in app.routes if isinstance(route, APIRoute)]
