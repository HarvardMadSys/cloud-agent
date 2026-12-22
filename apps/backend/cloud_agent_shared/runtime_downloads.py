"""What the control plane and a host say about agent CLIs downloaded on demand.

An admin's update becomes *targets*, exact versions sent on each heartbeat
answer. A host downloads each it lacks, checks it with one real turn and
reports progress; new chats switch once every online host holds it. A runtime
has at most two targets: the update, and the version it replaced, which new
chats use until the switch and Roll back returns to after it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

#: Used where ``AGENT_RUNTIME_REGISTRY_URL`` names none.
DEFAULT_REGISTRY_URL = "https://registry.npmjs.org"

#: As ``deploy/sandbox/install-runtimes.sh`` accepts it: npm resolves a partial
#: version or a dist-tag to whatever is newest.
EXACT_VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$")
VERSION_MAX_CHARS = 64

MAX_TARGETS_PER_RUNTIME = 2
#: The most reports one heartbeat may carry.
MAX_REPORTS = 32

DOWNLOADING = "downloading"
#: The version passed its check; this host can start chats on it.
READY = "ready"
#: The download or the check failed; only a new nonce makes the host try again.
FAILED = "failed"
DOWNLOAD_STATES = frozenset({DOWNLOADING, READY, FAILED})
DOWNLOAD_ERROR_MAX_CHARS = 300
#: An opaque per-request token; a retry is a new one.
_NONCE = re.compile(r"^[0-9A-Za-z-]{1,64}$")
#: ``npm install --before``: an ISO-8601 UTC instant.
_BEFORE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")


def is_exact_version(value: object) -> bool:
    """Whether ``value`` names one exact version, as the image build requires."""
    return (
        isinstance(value, str)
        and len(value) <= VERSION_MAX_CHARS
        and EXACT_VERSION.fullmatch(value) is not None
    )


def reports_version(output: str, version: str) -> bool:
    """Whether a CLI's ``--version`` output names exactly ``version``, as a whole token."""
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines:
        return False
    token = re.compile(r"(?<![0-9.])" + re.escape(version) + r"(?![0-9A-Za-z.+-])")
    return token.search(f" {lines[-1]} ") is not None


@dataclass(frozen=True)
class DownloadTarget:
    """One version every host should hold for one runtime.

    ``before`` pins npm's dependency resolution, so a host that downloads later
    installs the same tree.
    """

    runtime: str
    version: str
    before: str
    nonce: str

    def to_wire(self) -> dict[str, str]:
        """The target as a heartbeat answer carries it."""
        return {
            "runtime": self.runtime,
            "version": self.version,
            "before": self.before,
            "nonce": self.nonce,
        }

    @classmethod
    def from_wire(cls, value: object) -> DownloadTarget | None:
        """The target ``value`` describes, or None if any part is unusable."""
        if not isinstance(value, dict):
            return None
        runtime = value.get("runtime")
        version = value.get("version")
        before = value.get("before")
        nonce = value.get("nonce")
        if not (
            isinstance(runtime, str)
            and 0 < len(runtime) <= 64
            and is_exact_version(version)
            and isinstance(before, str)
            and _BEFORE.fullmatch(before)
            and isinstance(nonce, str)
            and _NONCE.fullmatch(nonce)
        ):
            return None
        return cls(runtime=runtime, version=str(version), before=before, nonce=nonce)


@dataclass(frozen=True)
class DownloadReport:
    """What one host says about one target."""

    runtime: str
    version: str
    nonce: str
    state: str
    #: 0 to 100, for the progress bar.
    progress: int = 0
    error: str | None = None

    def to_wire(self) -> dict[str, Any]:
        """The report as a heartbeat carries it."""
        return {
            "runtime": self.runtime,
            "version": self.version,
            "nonce": self.nonce,
            "state": self.state,
            "progress": self.progress,
            "error": self.error,
        }

    @classmethod
    def from_wire(cls, value: object) -> DownloadReport | None:
        """The report ``value`` describes, or None if any part is unusable."""
        if not isinstance(value, dict):
            return None
        runtime = value.get("runtime")
        version = value.get("version")
        nonce = value.get("nonce")
        state = value.get("state")
        progress = value.get("progress", 0)
        error = value.get("error")
        if not (
            isinstance(runtime, str)
            and 0 < len(runtime) <= 64
            and is_exact_version(version)
            and isinstance(nonce, str)
            and _NONCE.fullmatch(nonce)
            # Type first: an unhashable value would make the lookup raise.
            and isinstance(state, str)
            and state in DOWNLOAD_STATES
            and isinstance(progress, int)
            and not isinstance(progress, bool)
            and 0 <= progress <= 100
            and (error is None or isinstance(error, str))
        ):
            return None
        return cls(
            runtime=runtime,
            version=str(version),
            nonce=nonce,
            state=state,
            progress=progress,
            error=None if error is None else error[:DOWNLOAD_ERROR_MAX_CHARS],
        )


def read_reports(value: object) -> list[DownloadReport]:
    """The usable reports in a heartbeat's ``runtime_downloads``, one per target."""
    if not isinstance(value, list):
        return []
    reports: dict[tuple[str, str], DownloadReport] = {}
    for raw in value[:MAX_REPORTS]:
        report = DownloadReport.from_wire(raw)
        if report is not None:
            reports[(report.runtime, report.version)] = report
    return list(reports.values())


def find_report(reports: object, runtime: str, version: str) -> DownloadReport | None:
    """One host's report on ``runtime`` ``version``, from its stored reports."""
    for report in read_reports(reports):
        if (report.runtime, report.version) == (runtime, version):
            return report
    return None
