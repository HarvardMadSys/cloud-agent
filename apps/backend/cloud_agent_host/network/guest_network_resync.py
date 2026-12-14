"""Skip a reused Kata guest's network rewrite while its files read back current (#1056).

Every activation of a running Kata group rewrites the guest's relay block in
``/etc/hosts`` and its one resolver in ``/etc/resolv.conf`` as guest root
(:meth:`~cloud_agent_host.network.chat_sandbox_network.ChatSandboxNetwork._sync_kata_guest_network`),
a ``docker exec`` through the Kata agent, even when nothing it would write has
changed. With the host setting ``kata_guest_network_resync_s`` above 0, the
sandbox manager skips it on an activation that reuses a running guest when
both of these hold:

* Docker's archive of the exact container, the read ``docker cp`` makes, holds
  both files as regular, root-owned files that neither group nor others may
  write, as the script's ``protected()`` requires, each holding exactly what
  the script would leave in place for the relay addresses this activation's
  reconciliation has just verified and for the deployment's resolver;
* in this boot of this container on this bridge, a rewrite carrying a fresh
  random mark was read back from both files on the host within the last
  ``kata_guest_network_resync_s`` seconds. That shows this guest's writes
  reach the files Docker's archive reads, as they do where Kata shares the
  bind-mounted files with its guest (virtio-fs), and as they do not where it
  copies them in. The guest's own ``protected()`` check, which every rewrite
  runs, last passed within that time too.

Otherwise it rewrites both files, with a new mark, and reads them back.

A rewrite that fails, or is not read back with its mark, proves nothing. For
one interval after it, that guest's activations rewrite exactly as at 0: the
original script, and no reads. Then a marked rewrite tries again. A host that
copies the files in so pays for one marked rewrite and its reads once an
interval, not at every activation.

No content is remembered between activations: each one reads both files
again. A block that a turn's own process or an older sandbox manager wrote
from stale relay addresses, a file Docker rewrote in place (a network connect
or disconnect) and an operator's edit are all seen, and rewritten. Only the
proof of sharing is kept, for one container boot, and it lapses.

What the host-side read cannot see stays bounded by the same lapse: a guest
whose ``/etc/hosts`` no longer is the shared file (a guest-root unmount, which
needs a capability no member holds) fails its next marked read-back, and is
rewritten at every activation from then on. Docker's archive read itself
chowns a container's network files back to its root before reading them
(moby's ``setupMounts``); their mode, which it leaves alone, is checked.

Turn processes never skip: only the sandbox manager is given the setting. At
0, the default, nothing here runs and the reuse path rewrites as before.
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
#: Room for one such file in a tar stream: headers, padding and end blocks.
MAX_ARCHIVE_BYTES = 2 * MAX_GUEST_FILE_BYTES
#: How long one archive read may take before the rewrite goes ahead without it.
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
    """ASCII text, which every guest locale decodes alike; ``None`` for anything else."""
    return content.decode("ascii") if content.isascii() else None


def _mark_line(line: str) -> str | None:
    """The mark a ``# sync`` line carries, without its newline; ``None`` if it is not one."""
    mark = line.removeprefix(SYNC_MARK_PREFIX)
    return mark if mark != line and _MARK.fullmatch(mark) else None


def settled_hosts_mark(content: bytes, entries: Mapping[str, str]) -> str | None:
    """The mark of a hosts file the script would leave as it is, or ``None``.

    As it is: one relay block, last in the file and listing exactly
    ``entries`` in the script's order and form, after text already in the
    script's form (trailing whitespace stripped, then one newline). ``""``
    is a current block without a mark, the kind an older sandbox manager or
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
    """``kata_guest_network_resync_s`` as applied; ``ValueError`` unless finite and not negative.

    A settings push checks it before it changes anything, so that the push
    applies whole or not at all.
    """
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
        #: The clock proofs are aged by.
        self.clock: Callable[[], float] = time.monotonic
        self._lock = threading.Lock()
        #: Each name's boot whose files a marked rewrite was read back from,
        #: and when that rewrite began (monotonic).
        self._shared: dict[str, tuple[_Boot, float]] = {}
        #: When a rewrite of each name last failed or was not read back. For
        #: one interval after it the name rewrites as at 0 (:meth:`tries`),
        #: and no rewrite begun earlier proves sharing, even one read back
        #: after it.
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
        """Whether ``name``'s activation goes through :meth:`resync`, not the rewrite at 0.

        Not while :attr:`enabled` is false, and not for one interval after a
        rewrite of ``name`` failed or was not read back with its mark.
        """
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

        Only for a name that :meth:`tries`. ``current`` is this activation's
        fresh inspection of a running Kata guest on exactly its bridge, with
        a start time; ``addresses`` are the relay addresses its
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
        """Drop proofs and withdrawals older than one interval. Under :attr:`_lock`.

        Neither can matter any more: such a proof has lapsed, and such a
        withdrawal holds back no name and refuses only rewrites begun before
        it, whose proofs would have lapsed too.
        """
        horizon = self.clock() - self.max_age_s
        self._shared = {key: proof for key, proof in self._shared.items() if proof[1] > horizon}
        self._withdrawn = {key: at for key, at in self._withdrawn.items() if at > horizon}


__all__ = [
    "HOSTS_PATH",
    "MAX_ARCHIVE_BYTES",
    "RESOLV_CONF_PATH",
    "GuestFile",
    "GuestNetworkResync",
    "guest_file",
    "resync_interval",
    "settled_hosts_mark",
    "settled_resolver_mark",
]
