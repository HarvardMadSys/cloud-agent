"""A new chat's source, prepared on a thread of its own while its container starts."""

from __future__ import annotations

import abc
import contextlib
import tempfile
import threading
from typing import TYPE_CHECKING, Any, BinaryIO

from cloud_agent_host.container.chat_sandbox_models import CHAT_WORKDIR
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.git.source_cancellation import SourcePreparationCancelled, check_source_stop

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_files import SandboxFiles

SOURCE_PREFETCH_JOIN_TIMEOUT_S = 2.0
#: How often a turn that waits for its source looks for a Stop.
_STOP_POLL_S = 0.2


def _wait_for(event: threading.Event, stopped: Callable[[], bool]) -> None:
    while not event.wait(_STOP_POLL_S):
        if stopped():
            raise SourcePreparationCancelled("the turn ended while its source was prepared")


def _spool() -> BinaryIO:
    # On disk, not in memory; it outlives the thread that writes it.
    return tempfile.TemporaryFile(prefix="cloud-agent-source-", suffix=".tar")


class SourcePrefetch(abc.ABC):
    """A new chat's source, cloned and archived while its container starts.

    Only the import waits for both; a failure is raised there. The manifests
    that choose an installation snapshot are published as soon as Git has
    listed them, before the archive is built.

    The thread is not a daemon, so its temporary directory is always removed.
    A subclass sets what its steps read before calling this constructor, which
    starts the thread. ``timed`` is entered there for as long as the work takes.
    """

    def __init__(self, timed: AbstractContextManager[None] | None = None) -> None:
        self._timed = timed or contextlib.nullcontext()
        self._lock = threading.Lock()
        self._listed = threading.Event()
        self._done = threading.Event()
        self._stop = threading.Event()
        self._discarded = False
        self._base_sha = ""
        self._lockfiles: dict[str, str] | None = None
        self._archive: Any = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._prepare, name="source-prefetch")
        self._thread.start()

    @abc.abstractmethod
    def _check_out(self, workdir: str, stop: threading.Event) -> str:
        """Make the source in the empty ``workdir`` and return its commit."""

    @abc.abstractmethod
    def _list_lockfiles(self, workdir: str, stop: threading.Event) -> dict[str, str] | None:
        """Each tracked dependency manifest's object id, or ``None`` when Git cannot say."""

    @abc.abstractmethod
    def _build_archive(self, workdir: str, out: BinaryIO, stop: threading.Event) -> None:
        """Write the checkout's normalized tar to ``out``."""

    def _prepare(self) -> None:
        archive: Any = None
        try:
            with self._timed, tempfile.TemporaryDirectory(prefix="cloud-agent-source-") as source:
                check_source_stop(self._stop)
                base_sha = self._check_out(source, self._stop)
                check_source_stop(self._stop)
                self._lockfiles = self._list_lockfiles(source, self._stop)
                self._listed.set()
                check_source_stop(self._stop)
                archive = _spool()
                self._build_archive(source, archive, self._stop)
                archive.flush()
                archive.seek(0)
        except BaseException as exc:
            if archive is not None:
                archive.close()
            self._error = exc
        else:
            with self._lock:
                if self._discarded:
                    archive.close()
                else:
                    self._base_sha, self._archive = base_sha, archive
        finally:
            # Releases the manifests' waiter after a failure too.
            self._listed.set()
            self._done.set()

    def lockfiles(self, *, stopped: Callable[[], bool] = lambda: False) -> dict[str, str] | None:
        """The checkout's dependency manifests once Git has listed them; ``None`` if it failed.

        Raises :class:`SourcePreparationCancelled` as :meth:`import_into` does.
        """
        _wait_for(self._listed, stopped)
        return None if self._error is not None else self._lockfiles

    def base_sha(self) -> str | None:
        """The commit the checkout resolved, once it is prepared."""
        self._done.wait()
        return self._base_sha or None

    def import_into(
        self,
        files: SandboxFiles,
        spec: ChatSandboxSpec,
        *,
        observer: operation_profiling.StageObserver | None = None,
        stopped: Callable[[], bool] = lambda: False,
    ) -> str:
        """Import the prepared archive into the chat and return its base commit.

        Raises :class:`SourcePreparationCancelled` once ``stopped`` says nobody needs it any more.
        """
        with operation_profiling.substage(observer, "source_wait"):
            _wait_for(self._done, stopped)
        if self._error is not None:
            raise self._error
        with self._lock:
            archive, self._archive = self._archive, None
        if archive is None:
            raise SandboxError("the prepared source was already discarded")
        try:
            with operation_profiling.substage(observer, "source_import"):
                files.import_archive(spec, CHAT_WORKDIR, archive)
        finally:
            archive.close()
        return self._base_sha

    def discard(self) -> None:
        """Cancel preparation and give its owner a bounded wait to clean up."""
        self._stop.set()
        with self._lock:
            self._discarded = True
            archive, self._archive = self._archive, None
        if archive is not None:
            archive.close()
        self._thread.join(timeout=SOURCE_PREFETCH_JOIN_TIMEOUT_S)
