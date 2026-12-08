"""Authenticated session identity returned to the frontend."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from cloud_agent.accounts.agent_access import (
    AgentAccess,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent.schemas.accounts import (
    AccountIdentity,  # noqa: TC001 — Pydantic resolves annotations at runtime.
    WaitlistEntry,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)


class SessionUserResponse(BaseModel):
    """Who the session says the caller is.

    ``id`` rather than ``user_id``: this is the shape ``apps/frontend/src/lib/api/
    session.ts`` was written against, and it is the contract for all three
    session routes.

    ``email``, ``waitlist`` and ``identity`` describe the account; a field
    with no value is left out of the body.
    """

    id: str
    agent_access: AgentAccess
    email: str | None = None
    waitlist: WaitlistEntry | None = None
    identity: AccountIdentity | None = None
    is_local_admin: bool | None = None


class ProviderFinishResponse(BaseModel):
    """What finishing a sign-in with the identity provider did.

    ``signed_in`` and ``created`` carry the session ``POST /v1/auth/login``
    answers; ``linked`` leaves the browser as it was and carries none.
    """

    outcome: Literal["signed_in", "created", "linked"]
    session: SessionUserResponse | None = None
