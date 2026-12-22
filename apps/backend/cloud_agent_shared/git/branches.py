"""The local branch a conversation's checkout is put on."""

from __future__ import annotations

import re


def branch_name_for(job_id: str) -> str:
    """Return the ``agent/<id>`` branch name, without dots, which git refuses in some refs."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "-", job_id).strip("-") or "unnamed"
    return f"agent/{safe}"
