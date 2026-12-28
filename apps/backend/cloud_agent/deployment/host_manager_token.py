"""Print one host's sandbox manager credential, for a host whose ``.env`` is kept by hand.

Server setup writes ``AGENT_SANDBOX_MANAGER_TOKEN`` on the hosts it installs. A host that
``deploy/host/deploy.sh`` deploys with its own ``.env`` needs the same value, which only the
control plane can derive::

    docker exec <project>-control-plane-1 python -m cloud_agent.deployment.host_manager_token <host>

The value is a secret: it opens that host's sandbox manager. Whoever can run this already
holds the container's database credential, and so the deployment.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys

from cloud_agent.schemas.hosts import HOST_NAME_PATTERN
from cloud_agent.tokens import sandbox_manager_token, signing_key_configured


class TokenRefused(Exception):
    """The credential cannot be derived here."""


def derive(host: str) -> str:
    """The credential of ``host``, from the settings this process has adopted.

    Raises:
        TokenRefused: The name is no host name, or no signing key is saved.
    """
    if not re.fullmatch(HOST_NAME_PATTERN, host):
        raise TokenRefused("the host name may hold letters, digits, '.', '_' and '-' only")
    if not signing_key_configured():
        raise TokenRefused("save the host and worker signing key in Admin Settings first")
    return sandbox_manager_token(host=host)


async def _connected(host: str) -> str:
    """Adopt the deployment's saved settings, which hold the signing key, and derive."""
    import asyncpg

    from cloud_agent.settings import initialize_settings
    from cloud_agent.storage.assembly import Storage

    dsn = os.environ.get("AGENT_DATABASE_URL")
    if not dsn:
        raise TokenRefused("AGENT_DATABASE_URL is not set; run this in the control-plane container")
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=1)
    try:
        await initialize_settings(Storage(pool).settings, seed=False)
        return derive(host)
    finally:
        await pool.close()


def main(argv: list[str] | None = None) -> int:
    """Print the credential, or the reason there is none on standard error."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("host", help="the host's name, as Admin shows it")
    args = parser.parse_args(argv)
    try:
        token = asyncio.run(_connected(args.host))
    except TokenRefused as exc:
        print(f"[host-manager-token] ERROR: {exc}", file=sys.stderr)
        return 1
    print(token)
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised by deployment
    sys.exit(main())
