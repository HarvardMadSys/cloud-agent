"""Joining the pool, and staying in it.

A one-time enrollment token, which names the host it may register as, is spent
for a lasting credential that opens heartbeat and claim for exactly one machine.
Removing the host revokes it. The credential is written to a file, never logged
and never passed in ``argv``: ``/proc/<pid>/cmdline`` is world-readable, and this
host runs untrusted repository code next door.
"""

from __future__ import annotations

import fcntl
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict, TypeVar, Unpack

from cloud_agent_host.control_plane_answers import is_own_refusal
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.service import incident_relay
from cloud_agent_shared.host_settings import admin_values
from cloud_agent_shared.sandbox_archive_settings import (
    SandboxArchivePolicy,
    SandboxArchivePolicyError,
)
from cloud_agent_shared.shared_protocol import (
    HEARTBEAT_RETAINED_MAX_ITEMS,
    HOST_LAUNCH_ERROR_MAX_CHARS,
    HOST_REQUEST_BODY_MAX_BYTES,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_shared.host_loops import HostLoopReport

logger = get_logger(__name__)

_T = TypeVar("_T")

ENV_ENROLL_TOKEN = "AGENT_ENROLL_TOKEN"
ENV_HOST_CREDENTIAL = "AGENT_HOST_CREDENTIAL"
ENV_CREDENTIAL_FILE = "AGENT_HOST_CREDENTIAL_FILE"

DEFAULT_CREDENTIAL_FILE = "/var/lib/hybridinference/agent-host-credential"

#: Used until a heartbeat answers with the control plane's own interval.
DEFAULT_HEARTBEAT_INTERVAL_S = 30.0

_TIMEOUT_S = 15.0

#: Each beat keeps up to one part in this many of its room and of its rows for
#: stopped retained groups, so that running groups filling a beat cannot keep them
#: off it for good.
STOPPED_FLOOR_SHARE = 100

#: What a beat could not carry is logged once it has lasted this many beats in a
#: row, and again only after as many without it: running groups taking turns move
#: the room from beat to beat.
UNFIT_STEADY_BEATS = 10

#: Every this many beats one is full: it carries each group's checkpoint receipt,
#: those the control plane said it holds included. So is the first beat after a
#: start, after one that was not answered, and after the control plane restarted.
FULL_BEAT_EVERY = 10

#: The marker changes at most twice per deployment; polled so a rollout does not
#: wait out a heartbeat interval.
READINESS_MARKER_POLL_S = 1.0

#: The status in which this runner may ask for work: a mirror of
#: ``cloud_agent.domain.host_pool.CLAIMABLE_STATUSES``, which this package cannot
#: import; ``test_host_enrollment.py`` asserts the two agree.
CLAIMABLE_STATUSES: tuple[str, ...] = ("online",)
#: ``cloud_agent.domain.host_pool.HOST_DRAINING``: this host takes no new turn on purpose.
DRAINING_STATUS = "draining"

#: Assumed until the first heartbeat answers. Safe, since the control plane gates
#: claims on the status itself, while guessing ``enrolling`` would idle every
#: restarted host for an interval.
DEFAULT_STATUS = "online"


class EnrollmentError(RuntimeError):
    """This machine cannot join, or cannot stay in, the pool."""


class HostRemoved(EnrollmentError):
    """The control plane no longer recognises this host, which must stop claiming."""


@dataclass
class _Steady:
    """Conditions logged once they last :data:`UNFIT_STEADY_BEATS` beats in a row."""

    #: Each condition not logged yet, and the beats in a row it has held.
    holding: dict[str, int] = field(default_factory=dict)
    #: Each condition logged, and the beats in a row it has been absent.
    logged: dict[str, int] = field(default_factory=dict)

    def update(self, present: list[str]) -> list[str]:
        """Count one beat in which ``present`` hold; return those that have now lasted."""
        started = []
        for key in dict.fromkeys(present):
            if key in self.logged:
                self.logged[key] = 0
            elif (beats := self.holding.get(key, 0) + 1) < UNFIT_STEADY_BEATS:
                self.holding[key] = beats
            else:
                self.holding.pop(key, None)
                self.logged[key] = 0
                started.append(key)
        current = set(present)
        self.holding = {key: beats for key, beats in self.holding.items() if key in current}
        for key in [key for key in self.logged if key not in current]:
            self.logged[key] += 1
            if self.logged[key] >= UNFIT_STEADY_BEATS:
                del self.logged[key]
        return started


@dataclass
class HostIdentity:
    """What this machine is in the pool, and what it authenticates with."""

    host: str
    credential: str
    status: str = DEFAULT_STATUS
    interval_s: float = DEFAULT_HEARTBEAT_INTERVAL_S
    #: An operator's number from the admin page; ``None`` applies the host's own
    #: default. Reset on every answer, so a cleared request does not linger.
    slots_desired: int | None = None
    #: What the last answered heartbeat carried, replaced whole on every answer and
    #: kept through a failed beat; ``None`` until the first.
    settings: dict[str, int] = field(default_factory=dict)
    sandbox_archive_settings: dict[str, Any] | None = None
    runtime_downloads: list[dict[str, Any]] | None = None
    #: ``""`` for the public registry.
    runtime_registry_url: str | None = None
    #: The sandbox id after which the next beat resumes listing stopped groups;
    #: ``None`` while every group fits in each beat.
    retained_resume_after: str | None = None
    #: The same for running groups, set only while they alone do not fit.
    running_resume_after: str | None = None
    #: What beats last logged of the groups they could not carry (:func:`_log_unfit`).
    oversized_logged: frozenset[str] = frozenset()
    crowded_out: _Steady = field(default_factory=_Steady)
    starved: _Steady = field(default_factory=_Steady)
    #: The checkpoint receipts the control plane said it holds since the last full
    #: beat; beats leave them out until the next one.
    checkpoints_held: frozenset[str] = frozenset()
    #: How many more beats may leave held receipts out before one is full.
    partial_beats_left: int = 0
    #: A different control-plane process makes the next beat full.
    control_plane_instance: str | None = None


def credential_path() -> Path:
    """Where this deployment keeps its host credential."""
    return Path(os.environ.get(ENV_CREDENTIAL_FILE) or DEFAULT_CREDENTIAL_FILE)


def load_credential() -> str:
    """Return the stored credential, the environment's first, or an empty string."""
    from_env = (os.environ.get(ENV_HOST_CREDENTIAL) or "").strip()
    if from_env:
        return from_env
    try:
        return credential_path().read_text().strip()
    except OSError:
        return ""


def store_credential(credential: str) -> None:
    """Persist a credential for the next start.

    The temporary file is new, unpredictably named, created without following a
    link, and 0600 before anything is written, so no other user can read it for
    even an instant. It is replaced into place whole.
    """
    path = credential_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        try:
            os.fchmod(fd, 0o600)
            data = credential.encode()
            while data:
                data = data[os.write(fd, data) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except BaseException:
        with suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    # The rename is durable only once the directory is: the enrollment token is
    # already spent, and a crash that loses the new entry cannot re-enroll.
    with suppress(OSError):
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def _encode(body: dict[str, Any]) -> bytes:
    """A request body as it is sent: JSON without the spaces it does not need."""
    return json.dumps(body, separators=(",", ":")).encode()


@dataclass(frozen=True)
class _RetainedFit:
    """What one beat carries of the retained groups, and where the next resumes."""

    #: The rows the beat carries.
    rows: list[dict[str, Any]]
    #: After the last stopped group carried, while stopped groups do not all fit.
    resume_after: str | None
    #: After the last running group carried, while running groups alone do not fit.
    running_resume_after: str | None
    #: The sandbox id and encoded size of each row larger than a whole beat.
    oversized: list[tuple[str, int]]
    #: The bytes running groups left this beat for stopped groups.
    left: int = 0
    #: The sandbox id and encoded size of each stopped row larger than ``left``.
    crowded: list[tuple[str, int]] = field(default_factory=list)
    #: Stopped groups waited, and the beat carried none of them.
    starved: bool = False


def _rotate(
    rows: list[dict[str, Any]],
    candidates: list[int],
    sizes: list[int],
    *,
    room: int,
    count: int,
    resume_after: str | None,
) -> tuple[list[int], str]:
    """As many ``candidates`` as fit in ``room`` bytes and ``count`` rows, and where to resume.

    Taken in sandbox-id order from the first after ``resume_after`` and round
    again; one too large for the room left is passed over for smaller ones behind
    it. The next round resumes after the last one taken, or just before the first
    passed over that fits ``room`` on its own, so that it leads that round: each
    candidate that fits every round's room is taken within as many rounds as there
    are candidates ahead of it.
    """
    order = sorted(candidates, key=lambda index: str(rows[index].get("sandbox_id")))
    if resume_after is not None:
        start = next(
            (
                position
                for position, index in enumerate(order)
                if str(rows[index].get("sandbox_id")) > resume_after
            ),
            0,
        )
        order = order[start:] + order[:start]
    taken: list[int] = []
    used = 0
    previous = resume_after or ""
    leads_next: str | None = None
    for index in order:
        if len(taken) == count:
            break
        if used + sizes[index] <= room:
            taken.append(index)
            used += sizes[index]
        elif leads_next is None and sizes[index] <= room:
            # Resuming past it could pass it over on every round.
            leads_next = previous
        previous = str(rows[index].get("sandbox_id"))
    if not taken:
        return taken, resume_after or ""
    if leads_next is not None:
        return taken, leads_next
    return taken, str(rows[taken[-1]].get("sandbox_id"))


def _fit_retained(
    rows: list[dict[str, Any]],
    *,
    room: int,
    resume_after: str | None,
    running_resume_after: str | None,
) -> _RetainedFit:
    """The retained rows one beat carries in ``room`` bytes, and where the next resumes.

    Every row when all fit. Otherwise every running group first: the control plane
    renews a live member's residency only from a beat that carries its group, and
    never once the lease has lapsed. Stopped groups take turns in the room left, of
    which they keep a floor (:data:`STOPPED_FLOOR_SHARE`), and running groups that
    exceed the rest take turns among themselves. An omitted group is never read as
    gone. A row larger than a whole beat is never carried.
    """
    sizes = [len(_encode(row)) + 1 for row in rows]  # each with its comma
    fits = [index for index, size in enumerate(sizes) if size <= room]
    oversized = [
        (str(rows[index].get("sandbox_id")), size)
        for index, size in enumerate(sizes)
        if size > room
    ]
    if len(fits) <= HEARTBEAT_RETAINED_MAX_ITEMS and sum(sizes[index] for index in fits) <= room:
        return _RetainedFit([rows[index] for index in fits], None, None, oversized)
    running = [index for index in fits if rows[index].get("running") is True]
    stopped = [index for index in fits if rows[index].get("running") is not True]
    # The stopped groups' floor, never more than they could use, nor so much
    # that a running row could no longer fit a beat at all.
    floor_rows = min(len(stopped), max(1, HEARTBEAT_RETAINED_MAX_ITEMS // STOPPED_FLOOR_SHARE))
    floor_bytes = min(
        room // STOPPED_FLOOR_SHARE,
        sum(sizes[index] for index in stopped),
        room - max((sizes[index] for index in running), default=0),
    )
    share_rows = HEARTBEAT_RETAINED_MAX_ITEMS - floor_rows
    running_after = None
    if len(running) > share_rows or sum(sizes[index] for index in running) > room - floor_bytes:
        running, running_after = _rotate(
            rows,
            running,
            sizes,
            room=room - floor_bytes,
            count=share_rows,
            resume_after=running_resume_after,
        )
    left = room - sum(sizes[index] for index in running)
    taken, after = (
        _rotate(
            rows,
            stopped,
            sizes,
            room=left,
            count=HEARTBEAT_RETAINED_MAX_ITEMS - len(running),
            resume_after=resume_after,
        )
        if stopped
        else ([], resume_after)
    )
    return _RetainedFit(
        [rows[index] for index in running + taken],
        after,
        running_after,
        oversized,
        left=left,
        crowded=[
            (str(rows[index].get("sandbox_id")), sizes[index])
            for index in stopped
            if sizes[index] > left
        ],
        starved=bool(stopped) and not taken,
    )


def _fit_beat(
    body: dict[str, Any], retained: list[dict[str, Any]] | None, identity: HostIdentity
) -> _RetainedFit | None:
    """Put the retained rows that fit into the beat ``body``, and say where the next resumes.

    No beat may exceed the host request body limit: a refused beat is a host the
    control plane counts offline. ``None`` rows were not observed this beat.
    """
    # Only this beat's answer may confirm incidents, and only those it carries.
    incident_relay.reset_carried()
    if retained is None:
        return None
    room = HOST_REQUEST_BODY_MAX_BYTES - len(_encode({**body, "retained_sandboxes": []}))
    fit = _fit_retained(
        retained,
        room=room,
        resume_after=identity.retained_resume_after,
        running_resume_after=identity.running_resume_after,
    )
    _log_unfit(identity, fit, room)
    for event, before, after in (
        ("agent_host_heartbeat_split", identity.retained_resume_after, fit.resume_after),
        (
            "agent_host_heartbeat_running_split",
            identity.running_resume_after,
            fit.running_resume_after,
        ),
    ):
        if before is None and after is not None:
            logger.warning(
                event,
                extra={"event": event, "listed": len(retained), "carried": len(fit.rows)},
            )
    body["retained_sandboxes"] = fit.rows
    for row in fit.rows:
        incident_relay.carry(row)
    return fit


def _receipt_id(row: dict[str, Any]) -> str | None:
    """The id of the checkpoint receipt ``row`` carries, if it carries one."""
    checkpoint = row.get("checkpoint")
    if isinstance(checkpoint, dict) and isinstance(checkpoint.get("checkpoint_id"), str):
        return checkpoint["checkpoint_id"]
    return None


def _without_held(
    rows: list[dict[str, Any]] | None, held: frozenset[str]
) -> list[dict[str, Any]] | None:
    """``rows`` with each checkpoint receipt the control plane holds sent as null."""
    if rows is None or not held:
        return rows
    return [{**row, "checkpoint": None} if _receipt_id(row) in held else row for row in rows]


def _hold_receipts(
    identity: HostIdentity,
    answer: dict[str, Any],
    fit: _RetainedFit | None,
    listed: list[dict[str, Any]] | None,
    *,
    full: bool,
    held: frozenset[str],
    left: int,
) -> None:
    """Keep what an answered beat says the control plane holds, and count down to a full beat.

    A receipt held before stays held while its group still lists it, until a full
    beat, whose answer alone says what is held after it.
    """
    if fit is None or listed is None:
        identity.checkpoints_held, identity.partial_beats_left = held, left
    else:
        carried = {receipt for row in fit.rows if (receipt := _receipt_id(row)) is not None}
        named = answer.get("checkpoints_held")
        acknowledged = carried.intersection(
            item for item in (named if isinstance(named, list) else ()) if isinstance(item, str)
        )
        kept = frozenset() if full else held.intersection(_receipt_id(row) for row in listed)
        identity.checkpoints_held = kept.union(acknowledged)
        identity.partial_beats_left = FULL_BEAT_EVERY - 1 if full else left - 1
    instance = answer.get("control_plane_instance")
    if not isinstance(instance, str) or identity.control_plane_instance not in (None, instance):
        identity.partial_beats_left = 0
    identity.control_plane_instance = instance if isinstance(instance, str) else None


def _log_unfit(identity: HostIdentity, fit: _RetainedFit, room: int) -> None:
    """Log the groups beats cannot carry when that is news, not on every beat."""
    oversized = frozenset(sandbox_id for sandbox_id, _ in fit.oversized)
    if oversized != identity.oversized_logged:
        # Never carried: the control plane cannot hear of these groups.
        for sandbox_id, size in fit.oversized:
            logger.warning(
                "agent_host_heartbeat_row_too_large",
                extra={
                    "event": "agent_host_heartbeat_row_too_large",
                    "sandbox_id": sandbox_id,
                    "bytes": size,
                    "room": room,
                },
            )
    identity.oversized_logged = oversized
    sizes = dict(fit.crowded)
    for sandbox_id in identity.crowded_out.update(list(sizes)):
        logger.warning(
            "agent_host_heartbeat_row_crowded_out",
            extra={
                "event": "agent_host_heartbeat_row_crowded_out",
                "sandbox_id": sandbox_id,
                "bytes": sizes[sandbox_id],
                "room": fit.left,
            },
        )
    if identity.starved.update(["stopped"] if fit.starved else []):
        logger.warning(
            "agent_host_heartbeat_stopped_starved",
            extra={
                "event": "agent_host_heartbeat_stopped_starved",
                "waiting": len(fit.crowded),
                "room": fit.left,
            },
        )


def _post(url: str, body: dict[str, Any], *, bearer: str = "") -> dict[str, Any]:
    """POST JSON and return the parsed answer.

    Raises:
        HostRemoved: On the control plane's own 401 or 403: the credential is not, or is
            no longer, one it accepts.
        EnrollmentError: On anything else, a proxy's 401 or 403 included.
    """
    payload = _encode(body)
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    if bearer:
        request.add_header("Authorization", f"Bearer {bearer}")
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            answer = exc.read()
        except (OSError, http.client.HTTPException):
            # Cut off, so it does not tell whose it is.
            answer = b""
        detail = answer[:300].decode(errors="replace")
        if exc.code in (401, 403) and is_own_refusal(exc.code, answer):
            raise HostRemoved(f"{exc.code} from {url}: {detail}") from exc
        raise EnrollmentError(f"{exc.code} from {url}: {detail}") from exc
    # ``OSError``, not ``URLError``: a peer that resets an already-open socket
    # surfaces raw from http.client.
    except (OSError, ValueError) as exc:
        raise EnrollmentError(f"{url} unreachable: {exc}") from exc


def _register(
    *,
    base_url: str,
    host: str,
    enroll_token: str,
    sandbox_manager_url: str | None,
    slots_total: int | None,
    capabilities: list[str] | None,
) -> HostIdentity:
    """Spend an enrollment token for this machine's lasting credential."""
    answer = _post(
        f"{base_url.rstrip('/')}/v1/agent/host/register",
        {
            "enroll_token": enroll_token,
            "name": host,
            "sandbox_manager_url": sandbox_manager_url,
            "slots_total": slots_total,
            "capabilities": capabilities or [],
            "labels": {"physical_host": physical_host}
            if (physical_host := os.environ.get("AGENT_PHYSICAL_HOST", "").strip())
            else {},
        },
    )
    credential = str(answer.get("credential") or "")
    if not credential:
        raise EnrollmentError("registration returned no credential")
    status = answer.get("status")
    if not isinstance(status, str) or not status:
        raise EnrollmentError("registration returned no status")
    identity = HostIdentity(
        host=str(answer.get("host") or host),
        credential=credential,
        status=status,
    )
    store_credential(credential)
    _warn_sandbox_manager_error(answer, identity.host)
    logger.info(
        "agent_host_registered",
        extra={"event": "agent_host_registered", "host": identity.host, "status": identity.status},
    )
    return identity


def _warn_sandbox_manager_error(answer: dict[str, Any], host: str) -> None:
    """Surface the control plane's verdict on the address we just reported.

    On stderr too: ``sandbox_host.sh up`` tails these logs, so a misconfigured
    deployment says so while somebody is still watching.
    """
    error = answer.get("sandbox_manager_error")
    if not error:
        return
    logger.warning(
        "agent_host_sandbox_manager_unusable",
        extra={
            "event": "agent_host_sandbox_manager_unusable",
            "host": host,
            "sandbox_manager_error": error,
        },
    )
    print(
        f"agent runner: the control plane cannot use this host's sandbox manager address: {error}\n"
        "  Files, terminals and git for every job on this host will fail until this is fixed.\n"
        "  On a remote runner host, check AGENT_SANDBOX_MANAGER_ADVERTISE_URL, the reverse\n"
        "  forward on the control-plane tunnel, and that AGENT_SANDBOX_MANAGER_TOKEN is\n"
        "  the one the control plane derives for this host's name.",
        file=sys.stderr,
        flush=True,
    )


class BeatReport(TypedDict, total=False):
    """What one beat reports; ``None`` leaves the control plane's last knowledge in place."""

    slots_total: int | None
    #: Why this host is not claiming; ``""`` is a positive "nothing wrong".
    launch_error: str | None
    #: Why it takes only turns of sandboxes it holds; every beat states it.
    new_sandbox_error: str
    sandbox_manager_url: str | None
    capabilities: list[str] | None
    #: ``""`` is shared-kernel runc.
    sandbox_runtime: str | None
    sandbox_image_digest: str | None
    #: The default version per runtime, and the whole menu this host holds.
    runtime_versions: dict[str, str] | None
    runtime_versions_available: dict[str, list[str]] | None
    #: Every retained group; a beat carries as many as fit and the next ones the rest.
    retained_sandboxes: list[dict[str, Any]] | None
    capacity: dict[str, Any] | None
    #: What this host applies, and what its own environment would give it.
    settings_applied: dict[str, int | float] | None
    settings_local: dict[str, int | float] | None
    sandbox_archive_settings_applied_revision: int | None
    runtime_downloads: list[dict[str, Any]] | None
    config_reports: dict[str, str] | None
    #: Of this process's loops and, when it answered, of the sandbox manager's.
    host_loops: HostLoopReport


def heartbeat(
    *,
    base_url: str,
    identity: HostIdentity,
    on_residencies_lost: Callable[[list[dict[str, Any]]], None] | None = None,
    on_retained_sandboxes_stop: Callable[[list[dict[str, Any]]], None] | None = None,
    **report: Unpack[BeatReport],
) -> HostIdentity:
    """Report liveness and capacity, and read back onto ``identity`` what the pool decided."""
    retained_sandboxes = report.get("retained_sandboxes")
    launch_error = report.get("launch_error")
    body: dict[str, Any] = {
        **report,
        "retained_sandboxes": None,
        # The control plane refuses a beat with an overlong reason.
        "launch_error": (
            None if launch_error is None else launch_error[:HOST_LAUNCH_ERROR_MAX_CHARS]
        ),
        "new_sandbox_error": report.get("new_sandbox_error", "")[:HOST_LAUNCH_ERROR_MAX_CHARS],
        "physical_host": os.environ.get("AGENT_PHYSICAL_HOST", "").strip() or None,
    }
    full = identity.partial_beats_left <= 0
    held, left = identity.checkpoints_held, identity.partial_beats_left
    fit = _fit_beat(
        body, _without_held(retained_sandboxes, frozenset() if full else held), identity
    )
    # A beat that is not answered makes the next one full.
    identity.checkpoints_held, identity.partial_beats_left = frozenset(), 0
    answer = _post(
        f"{base_url.rstrip('/')}/v1/agent/host/heartbeat", body, bearer=identity.credential
    )
    if fit is not None:
        # Only an answered beat moves on.
        identity.retained_resume_after = fit.resume_after
        identity.running_resume_after = fit.running_resume_after
    _warn_sandbox_manager_error(answer, identity.host)
    lost = answer.get("residencies_lost")
    if lost and on_residencies_lost is not None:
        # Each names its generation, so a late answer cannot end a successor residency.
        on_residencies_lost([item for item in lost if isinstance(item, dict)])
    incident_relay.settle(answer.get("incidents"))
    stop_retained = answer.get("retained_sandboxes_stop")
    if stop_retained and on_retained_sandboxes_stop is not None:
        on_retained_sandboxes_stop([item for item in stop_retained if isinstance(item, dict)])
    archive_settings = answer.get("sandbox_archive_settings")
    if not isinstance(archive_settings, dict):
        raise EnrollmentError("heartbeat returned invalid sandbox archive settings")
    try:
        archive_settings = SandboxArchivePolicy.from_mapping(archive_settings).as_dict()
    except SandboxArchivePolicyError as exc:
        raise EnrollmentError("heartbeat returned invalid sandbox archive settings") from exc
    targets = answer.get("runtime_downloads")
    registry = answer.get("runtime_registry_url")
    if not isinstance(targets, list) or not isinstance(registry, str):
        raise EnrollmentError("heartbeat returned no agent version targets or registry")

    identity.status = str(answer.get("status") or identity.status)
    interval = answer.get("heartbeat_interval_seconds")
    if isinstance(interval, (int, float)) and interval > 0:
        identity.interval_s = float(interval)
    desired = answer.get("slots_desired")
    identity.slots_desired = (
        int(desired) if isinstance(desired, int) and not isinstance(desired, bool) else None
    )
    # Never wider than the bounds this host was built with.
    identity.settings = admin_values(answer.get("settings"))
    identity.sandbox_archive_settings = archive_settings
    identity.runtime_downloads = [item for item in targets if isinstance(item, dict)]
    identity.runtime_registry_url = registry
    _hold_receipts(identity, answer, fit, retained_sandboxes, full=full, held=held, left=left)
    return identity


def ensure_enrolled(
    *,
    base_url: str,
    host: str,
    sandbox_manager_url: str | None = None,
    slots_total: int | None = None,
    capabilities: list[str] | None = None,
) -> HostIdentity:
    """Return this machine's identity, enrolling if it has a token and no credential.

    Under a lock: processes that share the credential file would each spend the
    one-time token. Raises ``RuntimeError`` with neither credential nor token.
    """
    with _enrollment_lock():
        credential = load_credential()
        if credential:
            return HostIdentity(host=host, credential=credential)
        token = (os.environ.get(ENV_ENROLL_TOKEN) or "").strip()
        if not token:
            raise RuntimeError(
                "shared-live sandbox execution requires an enrolled host identity; "
                "configure AGENT_ENROLL_TOKEN or a persisted host credential"
            )
        return _register(
            base_url=base_url,
            host=host,
            enroll_token=token,
            sandbox_manager_url=sandbox_manager_url,
            slots_total=slots_total,
            capabilities=capabilities,
        )


@contextmanager
def _enrollment_lock() -> Iterator[None]:
    """Serialize load-or-register across every runner process on this machine.

    On the credential's own directory, the volume they share. Where the lock file
    cannot be created it proceeds unlocked; the control plane settles the race.
    """
    path = credential_path().parent / ".enroll.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("w")
    except OSError:
        yield
        return
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        handle.close()


class HostHeartbeat:
    """Heartbeats on a daemon thread for as long as the runner is up.

    ``report`` is asked on every beat, so nothing stale is sent. A callback that
    raises is logged and the beats go on.
    """

    def __init__(
        self,
        *,
        base_url: str,
        identity: HostIdentity,
        report: Callable[[], BeatReport] = lambda: {},
        readiness_marker: str | None = None,
        on_settings: Callable[[dict[str, int]], None] | None = None,
        on_sandbox_archive_settings: Callable[[dict[str, Any]], None] | None = None,
        on_runtime_downloads: Callable[[list[dict[str, Any]]], None] | None = None,
        on_runtime_registry: Callable[[str], object] | None = None,
        on_residencies_lost: Callable[[list[dict[str, Any]]], None] | None = None,
        on_retained_sandboxes_stop: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> None:
        self._base_url = base_url
        self._identity = identity
        self._report = report
        self._readiness_marker = (readiness_marker or "").strip() or None
        self._readiness_marker_value = self._read_readiness_marker()
        self._on_settings = on_settings
        self._on_sandbox_archive_settings = on_sandbox_archive_settings
        self._on_runtime_downloads = on_runtime_downloads
        self._on_runtime_registry = on_runtime_registry
        self._on_residencies_lost = on_residencies_lost
        self._on_retained_sandboxes_stop = on_retained_sandboxes_stop
        self._stop = threading.Event()
        #: Set to cut the wait between beats short.
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        #: Set when the control plane says this host is gone; in-flight work goes on.
        self.removed = threading.Event()

    @property
    def credential(self) -> str:
        """This host's own claim credential, from which the control plane reads the host."""
        return self._identity.credential

    @property
    def claimable(self) -> bool:
        """Whether this runner should ask for more work."""
        return not self.removed.is_set() and self._identity.status in CLAIMABLE_STATUSES

    def start(self) -> None:
        """Begin heartbeating."""
        self._thread = threading.Thread(target=self._run, daemon=True, name="agent-host-heartbeat")
        self._thread.start()

    def stop(self) -> None:
        """Stop heartbeating and join."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def wake(self) -> None:
        """Send the next beat as soon as the thread is free, not on the timer."""
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                heartbeat(
                    base_url=self._base_url,
                    identity=self._identity,
                    on_residencies_lost=self._on_residencies_lost,
                    on_retained_sandboxes_stop=self._on_retained_sandboxes_stop,
                    **self._report(),
                )
                # The registry before the targets that will use it, and the settings before
                # the archive policy, which lets this host claim.
                identity = self._identity
                self._apply(
                    "agent_runtime_registry_apply_failed",
                    self._on_runtime_registry,
                    identity.runtime_registry_url,
                )
                self._apply(
                    "agent_host_settings_apply_failed", self._on_settings, identity.settings
                )
                self._apply(
                    "agent_sandbox_archive_settings_apply_failed",
                    self._on_sandbox_archive_settings,
                    identity.sandbox_archive_settings,
                )
                self._apply(
                    "agent_runtime_downloads_apply_failed",
                    self._on_runtime_downloads,
                    identity.runtime_downloads,
                )
            except HostRemoved:
                # Definitive: retrying a refusal that names us cannot succeed.
                self.removed.set()
                logger.warning(
                    "agent_host_credential_rejected",
                    extra={
                        "event": "agent_host_credential_rejected",
                        "host": self._identity.host,
                    },
                )
                return
            except EnrollmentError:
                logger.warning(
                    "agent_host_heartbeat_failed",
                    exc_info=True,
                    extra={"event": "agent_host_heartbeat_failed", "host": self._identity.host},
                )
            except Exception:
                # A thread that dies is never restarted, and the host would read
                # offline while it claims work normally.
                logger.exception(
                    "agent_host_heartbeat_crashed",
                    extra={"event": "agent_host_heartbeat_crashed", "host": self._identity.host},
                )
            self._wait_for_next_beat()

    def _apply(
        self, failed: str, callback: Callable[[_T], object] | None, value: _T | None
    ) -> None:
        """Hand one answered value on, without letting a failure stop the beats."""
        if callback is None or value is None:
            return
        try:
            callback(value)
        except Exception:
            logger.exception(failed, extra={"event": failed, "host": self._identity.host})

    def _wait_for_next_beat(self) -> None:
        """Sleep one interval, waking early for :meth:`wake`, :meth:`stop` or a marker move.

        The control plane's rollout fence admits nothing until a beat carries the
        SHA a deployment writes to the marker file.
        """
        if self._readiness_marker is None:
            self._wake.wait(self._identity.interval_s)
            self._wake.clear()
            return
        deadline = time.monotonic() + self._identity.interval_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if self._wake.wait(min(READINESS_MARKER_POLL_S, remaining)):
                self._wake.clear()
                return
            if self._readiness_marker_moved():
                return

    def _readiness_marker_moved(self) -> bool:
        """Whether the readiness marker changed since the last beat.

        An empty read is not a change: the file is truncated in place, so a poll
        can land inside that write.
        """
        current = self._read_readiness_marker()
        if not current or current == self._readiness_marker_value:
            return False
        self._readiness_marker_value = current
        return True

    def _read_readiness_marker(self) -> str:
        """The marker's current value, or an empty string when it is unreadable."""
        if self._readiness_marker is None:
            return ""
        try:
            return Path(self._readiness_marker).read_text().strip()
        except OSError:
            return ""
