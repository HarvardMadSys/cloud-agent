"""What CloudLab's refusals of an API token tell the administrator to do.

Split from :mod:`cloud_agent.providers.compute.cloudlab`. The messages are
fixed text: the Portal's own error body is never shown, since it could echo
the credential.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The Portal's 401 for a token whose CloudLab user was removed or deactivated
#: ("No such user: <uid index>"). The token still decodes and has not expired,
#: so neither refreshing it nor checking again helps: only a token made by an
#: active user does.
_USER_GONE = re.compile(r"\bno such user\b", re.IGNORECASE)

TOKEN_REJECTED = (
    "CloudLab rejected this API token. Save a current Portal API token on this CloudLab account."
)
TOKEN_USER_GONE = (
    "CloudLab no longer has the user this API token belongs to. Sign in to CloudLab as an "
    "active user, create a Portal API token, and save it on this CloudLab account."
)


def token_user_gone(error_parts: Iterable[str]) -> bool:
    """Whether a refusal's public message strings say the token's user is gone."""
    return any(_USER_GONE.search(part) for part in error_parts)


def token_rejection(reason_code: object) -> str:
    """The administrator's next step for a 401 with this provider reason code."""
    return TOKEN_USER_GONE if reason_code == "account_not_found" else TOKEN_REJECTED
