"""Where this deployment keeps its host credential.

What a host must not lose, such as its receipts, is kept in the same directory.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_CREDENTIAL_FILE = "AGENT_HOST_CREDENTIAL_FILE"

DEFAULT_CREDENTIAL_FILE = "/var/lib/hybridinference/agent-host-credential"


def credential_path() -> Path:
    """Where this deployment keeps its host credential."""
    return Path(os.environ.get(ENV_CREDENTIAL_FILE) or DEFAULT_CREDENTIAL_FILE)
