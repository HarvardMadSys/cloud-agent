"""First-run setup: the one-time code that creates the first administrator.

While the deployment has no administrator, one code is stored in ``agent_local_setup``, so every
process accepts it and a restart keeps it, and each logs it at startup. ``POST
/v1/auth/setup/admin`` exchanges it. It is stored in plaintext: whoever can read that table can
already read everything beside it.
"""

from __future__ import annotations

import secrets
from typing import Protocol

from cloud_agent.logging_utils import get_logger

logger = get_logger(__name__)

#: Read off a log and typed by hand, so no 0/O or 1/I.
SETUP_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class _SetupCodes(Protocol):
    """Where the code is kept: ``Storage.local_accounts``."""

    async def setup_code(self, new_code: str) -> str | None: ...


def new_setup_code() -> str:
    """Twelve characters (60 bits) in three groups of four."""
    raw = "".join(secrets.choice(SETUP_CODE_ALPHABET) for _ in range(12))
    return "-".join(raw[i : i + 4] for i in range(0, 12, 4))


def normalize_setup_code(value: str) -> str:
    """The code as stored, from what an operator typed."""
    return value.strip().upper().replace(" ", "")


async def announce_setup_code(accounts: _SetupCodes) -> None:
    """Log the pending setup code at startup; nothing once an administrator exists."""
    code = await accounts.setup_code(new_setup_code())
    if code is not None:
        logger.warning(
            "agent_local_setup_pending: create the first administrator at /setup/administrator "
            "with this one-time setup code: %s",
            code,
            extra={"event": "agent_local_setup_pending"},
        )
