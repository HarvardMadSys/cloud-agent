"""Ids for the rows the control plane creates; each prefix is part of the stored id."""

from __future__ import annotations

import secrets

JOB_ID_PREFIX = "ajob_"
THREAD_ID_PREFIX = "athr_"


def new_job_id() -> str:
    """Generate a new agent job id."""
    return f"{JOB_ID_PREFIX}{secrets.token_hex(8)}"


def new_thread_id() -> str:
    """Generate a stable conversation id shared by a thread's runs."""
    return f"{THREAD_ID_PREFIX}{secrets.token_hex(8)}"


def new_session_fork_id() -> str:
    """Generate one shared native-session fork operation id."""
    return f"asfork_{secrets.token_hex(16)}"


def new_sandbox_id() -> str:
    """Generate the id of the sandbox a Fork gives its chat; a host names those of new chats."""
    return f"asbx_{secrets.token_hex(16)}"


def new_pending_message_id() -> str:
    """Generate the id of one message waiting in a conversation's queue."""
    return f"apmsg_{secrets.token_hex(12)}"


def new_team_id() -> str:
    """Generate the stable, opaque id of a team; its name carries no authority."""
    return f"ateam_{secrets.token_hex(8)}"


def new_team_invitation_id() -> str:
    """Generate the id of one single-use team invitation (not its link token)."""
    return f"atinv_{secrets.token_hex(12)}"


def new_team_join_request_id() -> str:
    """Generate the id of the join request a claimed invitation creates."""
    return f"atjr_{secrets.token_hex(12)}"


def new_project_id() -> str:
    """Generate the stable opaque id of an owner's named multi-repository project."""
    return f"aproj_{secrets.token_hex(8)}"
