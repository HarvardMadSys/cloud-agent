"""Give a forked chat a sandbox of its own: a new container with a copy of the files.

The original is held still while its files are read, so the copy is of one moment. The new container
is made from the plain sandbox image. Agents have no root, so everything they can have changed and
that a chat needs lies in :data:`SHARED_FOLDERS` and in the chat's own home.
"""

from __future__ import annotations

import logging
import time
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent_host.archive.sandbox_archives import free_scratch_bytes
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_STATE_DIR,
    CHAT_UPLOADS_DIR,
    CHAT_WORKDIR,
    MEMBER_UID_BASE,
)
from cloud_agent_host.container.sandbox import SANDBOX_HOME, SandboxError
from cloud_agent_host.member_setup.history_program import run_history
from cloud_agent_host.member_setup.member_homes import member_home
from cloud_agent_host.member_setup.tree_copy import (
    CopyTooSlow,
    DiskFull,
    copy_tree,
    says_disk_full,
)
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.supervisor.workspace_history import RESTORE_S, held_still, most_bytes
from cloud_agent_host.workspace_history.guest_files import HistoryError
from cloud_agent_shared.git.branches import branch_name_for
from cloud_agent_shared.shared_protocol import FORK_FILES_S

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
    from cloud_agent_host.supervisor.group_registration import GroupRegistration
    from cloud_agent_host.supervisor.shared_session_state import (
        SharedMemberManifest,
        SharedSessionState,
        _Group,
    )

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

#: What every chat of a sandbox uses. The host's own state in :data:`SANDBOX_HOME` includes the
#: workspace history. Logins are on tmpfs, so no copy holds one.
SHARED_FOLDERS = (CHAT_WORKDIR, CHAT_STATE_DIR, SANDBOX_HOME, CHAT_UPLOADS_DIR)
#: Seconds for saving the files and for copying them, during which the original waits.
CAPTURE_S = 10.0
COPY_S = 90.0
#: The most points that can be asked for.
MOST_POINTS = 100
_DOCKER_S = 60.0
#: A step that fails with less than this left of :data:`FORK_FILES_S` was cut short by it.
_CUT_SHORT_S = 10.0

#: Why the files could not be copied. The web app translates these sentences.
_NO_ROOM = (
    "This server has no room for a copy of the files now. Try again later, or start a new chat in "
    "the same workspace."
)
_DISK_FULL = (
    "The disk is too full for a copy of the files. Try again later, or start a new chat in the same "
    "workspace."
)
_TOO_SLOW = (
    "Copying the files took too long. Try again later, or start a new chat in the same workspace."
)
_TOO_LARGE = (
    "The files are too many or too large to copy. Start a new chat in the same workspace instead."
)
_NOT_STARTED = "The sandbox did not answer, so its files were not copied. Try again."
_NOT_WRITABLE = (
    "The files could not be put back to that message, because one of them cannot be replaced. Fork "
    "the latest message instead, or start a new chat in the same workspace."
)
_FAILURES = {
    "no_space": _DISK_FULL,
    "timed_out": _TOO_SLOW,
    "too_large": _TOO_LARGE,
    "not_started": _NOT_STARTED,
    "not_opened": _NOT_STARTED,
    "not_writable": _NOT_WRITABLE,
}

# Moves each checked out repository from the original chat's branch to the new one's, and changes no
# file. Run as the new chat's own user, since the repository's configuration is the agents'. One that
# Git cannot move is left as it is, and the others are moved all the same. A stopped rebase and a
# bisect name the branch they go back to, in a file that only the original's agent may be able to
# write, so it is replaced. Nothing runs in the new sandbox yet, so a lock is a leftover.
_BRANCH = """
kept=0
from=refs/heads/$1
to=refs/heads/$2
umask 002
goes_back() {
  [ -f "$1" ] && [ "$(cat "$1")" = "$2" ] || return 0
  git update-ref "$to" "$from" && printf '%s\\n' "$3" > "$1.new" && mv -f "$1.new" "$1"
}
for directory in /workspace /workspace/*; do
  [ -e "$directory/.git" ] || continue
  (
    cd "$directory" && state=$(git rev-parse --absolute-git-dir) || exit 1
    rm -f "$state/HEAD.lock" "$state/index.lock"
    branch=$(git symbolic-ref -q HEAD) || [ $? -eq 1 ] || exit 1
    if [ "$branch" = "$from" ]; then
      if git rev-parse -q --verify HEAD >/dev/null; then
        git update-ref "$to" HEAD || exit 1
      fi
      git symbolic-ref HEAD "$to" || exit 1
    fi
    goes_back "$state/rebase-merge/head-name" "$from" "$to" &&
      goes_back "$state/rebase-apply/head-name" "$from" "$to" &&
      goes_back "$state/BISECT_START" "$1" "$2"
  ) || kept=1
done
exit $kept
"""
_GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "safe.directory",
    "GIT_CONFIG_VALUE_0": "*",
    "GIT_CONFIG_KEY_1": "core.hooksPath",
    "GIT_CONFIG_VALUE_1": "/dev/null",
}


@dataclass(frozen=True)
class CopyRequest:
    """The sandbox a forked chat gets."""

    sandbox_id: str
    #: The start fence its row in the control plane begins with.
    start_seq: int
    #: The restore point its files go to; as they are now without one.
    point: str | None = None


@dataclass(frozen=True)
class CopyReceipt:
    """The sandbox that was made."""

    sandbox_id: str
    container_id: str
    container_name: str
    #: Whether its files are those of the point that was asked for, or as they were just now.
    files: Literal["point", "now"]


class FilesNotCopied(SandboxError):
    """The files could not be copied. The Fork's owner reads the message."""


def _reason(exc: BaseException, deadline: float) -> str | None:
    """What the owner is told of ``exc``, or None if there is nothing to say that helps."""
    if isinstance(exc, FilesNotCopied):
        return str(exc)
    # Docker says so itself when it creates or starts the new container.
    if isinstance(exc, DiskFull) or (isinstance(exc, SandboxError) and says_disk_full(str(exc))):
        return _DISK_FULL
    if isinstance(exc, CopyTooSlow):
        return _TOO_SLOW
    if isinstance(exc, HistoryError) and exc.code in _FAILURES:
        return _FAILURES[exc.code]
    if isinstance(exc, (HistoryError, SandboxError)) and time.monotonic() > deadline - _CUT_SHORT_S:
        return _TOO_SLOW
    return None


def _left(deadline: float) -> float:
    """The seconds until ``deadline``, if there are enough to begin another step."""
    left = deadline - time.monotonic()
    if left < _CUT_SHORT_S:
        raise FilesNotCopied(_TOO_SLOW)
    return left


class WorkspaceCopies:
    """Makes and removes the sandboxes of forked chats."""

    def __init__(
        self,
        state: SharedSessionState,
        *,
        lifecycle: GroupLifecycleController,
        registration: GroupRegistration,
        program: Callable[..., dict[str, Any]] = run_history,
        copy: Callable[..., None] = copy_tree,
    ) -> None:
        self._state = state
        self._manager = state.manager
        self._lifecycle = lifecycle
        self._registration = registration
        self._program = program
        self._copy = copy

    @staticmethod
    def spec(
        source: ChatSandboxSpec, chat: SharedMemberManifest, sandbox_id: str
    ) -> ChatSandboxSpec:
        """The new sandbox: the original's image and limits, with ``chat`` as its first chat."""
        return replace(
            source,
            thread_id=chat.thread_id,
            sandbox_id=sandbox_id,
            generation=1,
            labels={},
            origin_slot_id=chat.resident_slot_id or 0,
        )

    def made(self, thread_id: str, sandbox_id: str) -> _Group | None:
        """The complete sandbox ``sandbox_id``, if this host made it for ``thread_id``."""
        with self._state.lock:
            group = self._state.members.get(thread_id)
            if group is None or group.spec.sandbox_id != sandbox_id:
                return None
            # One found after a restart of this host is not known to be complete.
            return None if group.copy is None else group

    def make(
        self,
        source: _Group,
        source_thread_id: str,
        chat: SharedMemberManifest,
        request: CopyRequest,
        *,
        start_seq: int | None,
    ) -> CopyReceipt:
        """Make ``chat`` a running sandbox with the files of ``source``, or leave nothing.

        The caller holds the original's ``fork_mutex``. ``start_seq`` is the fence its start was
        counted under.
        """
        spec = self.spec(source.spec, chat, request.sandbox_id)
        self.remove(spec.thread_id, spec.sandbox_id)
        began = time.monotonic()
        deadline = began + FORK_FILES_S
        try:
            self._registration.register_manifest(spec, [chat])
            with self._state.lock:
                group, _member = self._state.member(chat.thread_id)
            self._require_room(source.inspection.container_id, group.inspection.container_id)
            _left(deadline)
            with held_still(
                self._state,
                self._lifecycle,
                source_thread_id,
                start_seq=start_seq,
                forking=True,
            ) as (_, container_id):
                held_at = time.monotonic()
                saved = self._save(source, container_id, wanted=request.point)
                setup = self._manager.read_environment_setup_marker(
                    source.spec, expected_container_id=container_id
                )
                self._copy_folders(container_id, group, chat.resident_slot_id or 0)
                # From here on the copy is nobody's but this method's until its container starts.
                copied_at = time.time_ns() if saved else None
            held_s = time.monotonic() - held_at
            _left(deadline)
            self._lifecycle.ensure_running(group, start_seq=request.start_seq)
            if setup is not None:
                self._manager.write_environment_setup_marker(
                    spec, setup, expected_container_id=group.inspection.container_id
                )
            with self._state.lock:
                group.history.copied_at, group.history.begun = copied_at, saved
            restored = self._restore(group, request, deadline)
            self._own_branch(source.spec, group, chat.resident_slot_id or 0)
        except BaseException as exc:
            reason = _reason(exc, deadline)
            self.remove(spec.thread_id, spec.sandbox_id)
            if reason is not None:
                logger.warning(
                    "workspace_not_copied: sandbox_id=%s from=%s seconds=%.2f",
                    spec.sandbox_id,
                    source.spec.sandbox_id,
                    time.monotonic() - began,
                    exc_info=True,
                    extra={"event": "workspace_not_copied"},
                )
                raise FilesNotCopied(reason) from exc
            if isinstance(exc, HistoryError):
                raise SandboxError(f"the files could not be copied: {exc}") from exc
            raise
        logger.info(
            "workspace_copied: sandbox_id=%s from=%s held=%.2f seconds=%.2f restored=%s",
            spec.sandbox_id,
            source.spec.sandbox_id,
            held_s,
            time.monotonic() - began,
            restored,
            extra={"event": "workspace_copied"},
        )
        return CopyReceipt(
            sandbox_id=group.spec.sandbox_id,
            container_id=group.inspection.container_id,
            container_name=group.spec.container_name,
            files="point" if restored else "now",
        )

    def remove(self, thread_id: str, sandbox_id: str) -> None:
        """Remove a new sandbox whose fork failed, whatever there is of it."""
        with self._state.lock:
            # Listed as being created, so that no reconciliation takes the container for a chat's.
            self._state.creating.add(sandbox_id)
            group = self._state.groups.pop(sandbox_id, None)
            members = [] if group is None else list(group.members.values())
            for member in members:
                if self._state.members.get(member.thread_id) is group:
                    self._state.members.pop(member.thread_id)
        try:
            for member in members:
                if member.transport is not None:
                    with suppress(Exception):
                        member.transport.close()
            if group is not None:
                self._manager.exact.proven.forget(group.spec)
            self._manager.remove_unfinished(thread_id, sandbox_id)
        finally:
            with self._state.lock:
                self._state.creating.discard(sandbox_id)
                self._state.condition.notify_all()

    def require_unused(
        self, thread_id: str, sandbox_id: str, *, generation: int, activation_generation: int
    ) -> None:
        """Refuse as busy a new chat's sandbox that anything here may still make or use."""
        with self._state.lock:
            self._refuse_later_activation_locked(thread_id, sandbox_id, activation_generation)
            # A request whose caller gave up goes on here: it is listed as creating, then admitting.
            group = self._state.groups.get(sandbox_id)
            if sandbox_id in self._state.creating or (
                group is not None
                and (
                    group.spec.generation != generation
                    or group.spec.thread_id != thread_id
                    or set(group.members) != {thread_id}
                    or group.members[thread_id].last_settled_job_id is not None
                    or self._state.is_admitting_locked(group)
                    or not group.lifecycle.is_quiescent()
                )
            ):
                raise SessionBusy("the sandbox is still being made or used")

    def remove_forgotten(
        self,
        thread_id: str,
        sandbox_id: str,
        *,
        activation_generation: int,
        refuse_from_now_on: Callable[[], None],
    ) -> None:
        """Remove a sandbox that the control plane has no record of any more.

        ``refuse_from_now_on`` keeps a request that still waits here from making it again. One that
        makes it now is waited for.
        """
        with self._state.lock:
            self._refuse_later_activation_locked(thread_id, sandbox_id, activation_generation)
        refuse_from_now_on()
        with self._state.lock:
            while sandbox_id in self._state.creating:
                self._state.condition.wait()
        self.remove(thread_id, sandbox_id)

    # --- steps ---

    def _refuse_later_activation_locked(
        self, thread_id: str, sandbox_id: str, activation_generation: int
    ) -> None:
        # A request can wait here until after its caller, and then finds the next turn's sandbox.
        group = self._state.groups.get(sandbox_id)
        member = None if group is None else group.members.get(thread_id)
        if member is not None and member.activation_generation > activation_generation:
            raise SessionBusy("a later turn has asked for the sandbox")

    def _require_room(self, source_id: str, copy_id: str) -> None:
        """Refuse a copy the disk has no room for: a full one would stop every chat's work.

        What counts is by how much the original outgrew a new container. Its own layer alone does
        not hold the files that a checkpoint brought back, which came in its image.
        """
        printed = self._manager.exact.run(
            [
                self._manager.backend.docker_binary, "container", "inspect", "--size",
                "--format", "{{.SizeRootFs}}", source_id, copy_id,
            ],
            timeout=_DOCKER_S,
        )  # fmt: skip
        sizes = printed.stdout.split()
        if printed.returncode or len(sizes) != 2 or not all(size.isdecimal() for size in sizes):
            raise SandboxError("Docker did not say how large the sandbox is")
        needed = int(sizes[0]) - int(sizes[1])
        # This process runs in a container, whose own files are on the disk Docker writes to.
        if free_scratch_bytes(Path("/")) < needed:
            raise FilesNotCopied(_NO_ROOM)

    def _save(self, source: _Group, container_id: str, *, wanted: str | None) -> bool:
        """Save the original's files as they are copied; whether the history now knows them all.

        Only where points are made: one is ``wanted`` for the copy, or this host has made some.
        """
        if wanted is None and not source.history.begun:
            return False
        try:
            answer = self._program(
                self._manager,
                source.spec,
                "capture",
                seconds=CAPTURE_S,
                expected_container_id=container_id,
                most_bytes=most_bytes(source.spec.disk_limit_mib),
                # The next run's point keeps to the setting again.
                most_points=MOST_POINTS,
                keep=wanted,
                copied_at=source.history.copied_at,
            )
        except (HistoryError, SandboxError) as exc:
            logger.warning(
                "workspace_copy_not_saved: sandbox_id=%s %s", source.spec.sandbox_id, exc
            )
            return False
        with self._state.lock:
            source.history.saved(answer["point"], source.history.uses, container_id)
        return True

    def _copy_folders(self, container_id: str, group: _Group, slot_id: int) -> None:
        # One after the other: Docker locks both containers while it copies.
        deadline = time.monotonic() + COPY_S
        for folder in (*SHARED_FOLDERS, member_home(slot_id)):
            self._copy(
                self._manager,
                source_id=container_id,
                source=folder,
                target_id=group.inspection.container_id,
                target=folder.rpartition("/")[0] or "/",
                what=f"{folder} of the original",
                timeout_s=max(1.0, deadline - time.monotonic()),
                # Made with the first attachment.
                may_be_missing=folder == CHAT_UPLOADS_DIR,
            )

    def _restore(self, group: _Group, request: CopyRequest, deadline: float) -> bool:
        """Put the copy's files back to the point asked for; False if that is no longer kept."""
        if request.point is None:
            return False
        history = group.history
        try:
            self._program(
                self._manager,
                group.spec,
                "restore",
                seconds=RESTORE_S,
                within=_left(deadline),
                expected_container_id=group.inspection.container_id,
                point=request.point,
                id=request.sandbox_id,
                copied_at=history.copied_at,
            )
        except HistoryError as exc:
            # A damaged one fails before any file is touched, and would on every try.
            if exc.code not in {"unknown_point", "damaged"}:
                raise
            return False
        with self._state.lock:
            # It knows the copy's own files now.
            history.copied_at = None
        return True

    def _own_branch(self, source: ChatSandboxSpec, group: _Group, slot_id: int) -> None:
        """Move the copy to the new chat's Git branch, where it was on the original's."""
        try:
            done = self._manager.exec_capture(
                group.spec,
                [
                    "/bin/sh", "-c", _BRANCH, "sh",
                    branch_name_for(source.thread_id), branch_name_for(group.spec.thread_id),
                ],
                env=_GIT_ENV,
                workdir="/",
                timeout_s=30,
                user_uid=MEMBER_UID_BASE + slot_id,
                user_gid=self._manager.backend.gid,
            )  # fmt: skip
            failure = (
                done.stderr.decode("utf-8", "replace").strip()[-300:] if done.returncode else None
            )
        except SandboxError as exc:
            failure = str(exc)
        with self._state.lock:
            group.history.use()
        if failure is not None:
            # A repository the agents broke; the chat goes on with it as it is.
            logger.warning(
                "workspace_copy_branch_kept: sandbox_id=%s %s", group.spec.sandbox_id, failure
            )
