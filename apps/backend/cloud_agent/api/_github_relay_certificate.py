"""When the GitHub relay's own certificate ends, and the warning before it does.

Every ``git`` and ``gh`` request of every sandbox fails its TLS check from that moment, and
nothing renews the certificate: an operator makes it with
``deploy/control-plane/github-relay-certs.sh``.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from cryptography import x509

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

logger = get_logger("cloud_agent.github_relay")

#: What uvicorn serves (``--ssl-certfile`` in deploy/control-plane/docker-compose.yml).
RELAY_CERTIFICATE = Path("/etc/cloud-agent/github-relay/relay.pem")
#: As the sample alert ``CloudAgentGitHubRelayCertificateEnding``.
WARN_BEFORE = timedelta(days=30)
CHECK_EVERY = timedelta(days=1)


def certificate_end(path: Path | None = None) -> datetime | None:
    """When the certificate in ``path`` ends, the earliest of a chain, or None without one.

    uvicorn reads the file once, at start, so this is asked once as well: a file replaced
    since is not what the relay serves.
    """
    try:
        chain = x509.load_pem_x509_certificates((path or RELAY_CERTIFICATE).read_bytes())
    except (OSError, ValueError):
        # Not a relay's container, or a file uvicorn refuses to start with.
        return None
    return min(certificate.not_valid_after_utc for certificate in chain)


def warn_of_end(end: datetime, now: datetime) -> None:
    """Log a warning in the last ``WARN_BEFORE``, and an error once the certificate ended."""
    if now < end - WARN_BEFORE:
        return
    ended = now >= end
    event = (
        "agent_github_relay_certificate_ended" if ended else "agent_github_relay_certificate_ending"
    )
    (logger.error if ended else logger.warning)(
        event, extra={"event": event, "ends_at": end.isoformat(), "days_left": (end - now).days}
    )


async def _keep_warning(end: datetime) -> None:
    while True:
        warn_of_end(end, datetime.now(UTC))
        await asyncio.sleep(CHECK_EVERY.total_seconds())


@asynccontextmanager
async def certificate_watched(end: datetime | None) -> AsyncIterator[None]:
    """Warn at start and then once a day for as long as the context is open."""
    if end is None:
        yield
        return
    watching = asyncio.create_task(_keep_warning(end))
    try:
        yield
    finally:
        watching.cancel()
        await asyncio.wait({watching})
