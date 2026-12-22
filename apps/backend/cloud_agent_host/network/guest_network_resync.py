"""Skip a reused Kata guest's network rewrite while its files read back current.

Every activation of a running Kata group rewrites the guest's relay block in ``/etc/hosts`` and its
resolver in ``/etc/resolv.conf`` as guest root. With the host setting
``kata_guest_network_resync_s`` above 0, an activation skips that when both of these hold:

* Docker's archive of the exact container holds both files as regular, root-owned files that neither
group nor others may write, each with exactly what the script would leave there for the relay
addresses this activation has just verified and the deployment's resolver;

* within the last ``kata_guest_network_resync_s`` seconds, in this boot of this container on this
bridge, a rewrite with a fresh random mark was read back from both files on the host. That shows
that the guest's writes reach the files Docker's archive reads, as they do where Kata shares the
bind-mounted files with its guest, and do not where it copies them in.

Otherwise it rewrites both files, with a new mark, and reads them back. A rewrite that fails, or is
not read back with its mark, proves nothing: for one interval that guest's activations rewrite as at
0, without reads.

No content is remembered between activations, so a stale block, a file Docker rewrote in place and
an operator's edit are all seen. A guest whose ``/etc/hosts`` stops being the shared file (which
needs a capability no member holds) fails its next marked read-back, so the skip ends within the
interval.
"""

from __future__ import annotations

import io
import math
import posixpath
import re
import secrets
import tarfile
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent_host.container.guest_root_exec import (
    RELAY_BLOCK_BEGIN,
    RELAY_BLOCK_END,
    SYNC_MARK_PREFIX,
)
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.operation_profiling import substage

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent_host.container.chat_sandbox_models import (
        ChatSandboxInspection,
        ChatSandboxSpec,
    )
    from cloud_agent_host.network.chat_sandbox_network import ChatNetworkContainers
    from cloud_agent_shared.operation_profiling import StageObserver

HOSTS_PATH = "/etc/hosts"
RESOLV_CONF_PATH = "/etc/resolv.conf"
#: The largest hosts file the guest script accepts.
MAX_GUEST_FILE_BYTES = 65536
#: Room for one such file in a tar stream.
MAX_ARCHIVE_BYTES = 2 * MAX_GUEST_FILE_BYTES
#: An archive read that takes longer leaves the rewrite to go ahead without it.
READ_TIMEOUT_S = 2.0
_MARK = re.compile(r"[0-9a-f]{32}")

#: A container boot on a bridge: its id, Docker's start time, and its networks.
_Boot = tuple[str, str, tuple[str, ...], tuple[tuple[str, str], ...]]


@dataclass(frozen=True)
class GuestFile:
    """One file as Docker's archive of a running container holds it."""

    content: bytes
    uid: int
    mode: int

    @property
    def protected(self) -> bool:
        """Root-owned and not writable by group or others, as the script requires."""
        return self.uid == 0 and not self.mode & 0o022


def guest_file(archive: bytes | None, path: str) -> GuestFile | None:
    """The one regular file a ``docker cp`` archive of ``path`` holds; ``None`` otherwise."""
    if archive is None:
        return None
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
            members = tar.getmembers()
            if len(members) != 1:
                return None
            member = members[0]
            if (
                member.name != posixpath.basename(path)
                or not member.isreg()
                or member.size > MAX_GUEST_FILE_BYTES
            ):
                return None
            stream = tar.extractfile(member)
            content = stream.read() if stream is not None else b""
    except (tarfile.TarError, OSError, EOFError):
        return None
    if len(content) != member.size:
        return None
    return GuestFile(content=content, uid=member.uid, mode=member.mode)


def _text(content: bytes) -> str | None:
    return content.decode("ascii") if content.isascii() else None


def _mark_line(line: str) -> str | None:
    mark = line.removeprefix(SYNC_MARK_PREFIX)
    return mark if mark != line and _MARK.fullmatch(mark) else None


def settled_hosts_mark(content: bytes, entries: Mapping[str, str]) -> str | None:
    """The mark of a hosts file the script would leave as it is, or ``None``.

    That is one relay block, last in the file and listing exactly ``entries`` in the script's order
    and form, after text already in the script's form. ``""`` is a current block without a mark, as
    a turn's own process writes.
    """
    text = _text(content)
    if text is None or text.count(RELAY_BLOCK_BEGIN) != 1 or text.count(RELAY_BLOCK_END) != 1:
        return None
    before, _, block = text.partition(RELAY_BLOCK_BEGIN)
    if before != before.rstrip() + "\n":
        return None
    hosts = "".join(f"{ip} {host}\n" for host, ip in sorted(entries.items())) + RELAY_BLOCK_END
    if block == hosts:
        return ""
    first, newline, rest = block.partition("\n")
    return _mark_line(first) if newline and rest == hosts else None


def settled_resolver_mark(content: bytes, resolver: str) -> str | None:
    """The mark of a ``resolv.conf`` naming exactly ``resolver``, or ``None``."""
    text = _text(content)
    desired = f"nameserver {resolver}\n"
    if text is None or not text.startswith(desired):
        return None
    rest = text.removeprefix(desired)
    if not rest:
        return ""
    return _mark_line(rest[:-1]) if rest.count("\n") == 1 and rest.endswith("\n") else None


def _boot(current: ChatSandboxInspection) -> _Boot:
    return (current.container_id, current.started_at, current.networks, current.network_ids)


def resync_interval(value: float) -> float:
    """``kata_guest_network_resync_s`` as applied; ``ValueError`` unless finite and not negative."""
    interval = float(value)
    if not math.isfinite(interval) or interval < 0:
        raise ValueError("the guest network resync interval must be finite and not negative")
    return interval


class GuestNetworkResync:
    """One sandbox manager's skips of the reuse path's guest network rewrite."""

    def __init__(self, containers: ChatNetworkContainers) -> None:
        self._containers = containers
        #: ``kata_guest_network_resync_s``; 0 rewrites at every activation.
        self.max_age_s = 0.0
        self.clock: Callable[[], float] = time.monotonic
        self._lock = threading.Lock()
        #: Each name's boot whose files a marked rewrite was read back from, and when it began.
        self._shared: dict[str, tuple[_Boot, float]] = {}
        #: When a rewrite of each name last failed or was not read back: no rewrite begun earlier
        #: proves sharing, even one read back later.
        self._withdrawn: dict[str, float] = {}

    def configure(self, max_age_s: float) -> None:
        """Apply ``kata_guest_network_resync_s``; a new value starts every proof over."""
        interval = resync_interval(max_age_s)
        with self._lock:
            if interval != self.max_age_s:
                self._shared.clear()
                self._withdrawn.clear()
            self.max_age_s = interval

    @property
    def enabled(self) -> bool:
        """Whether a rewrite may be skipped: a positive interval, and an API to read with."""
        return self.max_age_s > 0 and self._containers.backend.engine is not None

    def tries(self, name: str) -> bool:
        """Whether ``name``'s activation goes through :meth:`resync`, not the rewrite at 0."""
        with self._lock:
            withdrawn = self._withdrawn.get(name)
            return self.enabled and (
                withdrawn is None or self.clock() - withdrawn >= self.max_age_s
            )

    def resync(
        self,
        spec: ChatSandboxSpec,
        current: ChatSandboxInspection,
        addresses: dict[str, str],
        resolver: str,
        *,
        observer: StageObserver | None = None,
    ) -> None:
        """Rewrite the guest's relay hosts and resolver unless both read back current.

        Only for a name that :meth:`tries`. ``current`` is this activation's fresh inspection of a
        running Kata guest on exactly its bridge; ``addresses`` are the relay addresses its
        reconciliation verified.
        """
        name, boot = spec.container_name, _boot(current)
        if (
            self._sharing_proved(name, boot)
            and self._read(current, addresses, resolver, observer) is not None
        ):
            return
        mark = secrets.token_hex(16)
        began = self.clock()
        try:
            result = self._containers.sync_guest_network(spec, addresses, resolver, mark=mark)
        except BaseException:
            self._forget(name)
            raise
        if result.returncode != 0:
            self._forget(name)
            raise SandboxError("Kata guest network sync failed: " + result.stderr[:300])
        if self._read(current, addresses, resolver, observer) == (mark, mark):
            self._note(name, boot, began)
        else:
            self._forget(name)

    def _read(
        self,
        current: ChatSandboxInspection,
        addresses: dict[str, str],
        resolver: str,
        observer: StageObserver | None,
    ) -> tuple[str, str] | None:
        """Both files' marks when Docker's archive holds them protected and current."""
        engine = self._containers.backend.engine
        if engine is None:
            return None
        files: list[GuestFile] = []
        with substage(observer, "guest_network_read"):
            for path in (HOSTS_PATH, RESOLV_CONF_PATH):
                archive = engine.archive(
                    current.container_id,
                    path,
                    max_bytes=MAX_ARCHIVE_BYTES,
                    timeout=READ_TIMEOUT_S,
                )
                found = guest_file(archive, path)
                if found is None or not found.protected:
                    return None
                files.append(found)
        hosts, resolv = files
        hosts_mark = settled_hosts_mark(hosts.content, addresses)
        resolver_mark = settled_resolver_mark(resolv.content, resolver)
        if hosts_mark is None or resolver_mark is None:
            return None
        return hosts_mark, resolver_mark

    def _sharing_proved(self, name: str, boot: _Boot) -> bool:
        with self._lock:
            proof = self._shared.get(name)
            return (
                proof is not None and proof[0] == boot and self.clock() - proof[1] < self.max_age_s
            )

    def _note(self, name: str, boot: _Boot, began: float) -> None:
        with self._lock:
            if not self.max_age_s or began <= self._withdrawn.get(name, -math.inf):
                return
            self._prune()
            self._shared[name] = (boot, began)

    def _forget(self, name: str) -> None:
        with self._lock:
            self._prune()
            self._shared.pop(name, None)
            self._withdrawn[name] = self.clock()

    def _prune(self) -> None:
        """Drop proofs and withdrawals older than one interval, which can no longer matter."""
        horizon = self.clock() - self.max_age_s
        self._shared = {key: proof for key, proof in self._shared.items() if proof[1] > horizon}
        self._withdrawn = {key: at for key, at in self._withdrawn.items() if at > horizon}
