"""Who an owner is and whether they may use Agent, answered from this database.

Every owner check reads the account fresh, with no cache, so an administrator's change governs the
next request, claim and round.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.accounts.agent_access import AgentAccess
from cloud_agent.domain.accounts import account_standing, permissions_for
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.domain.accounts import AccountStanding
    from cloud_agent.ports.accounts import LocalAccountRepository

logger = get_logger(__name__)


class OwnerDirectoryError(Exception):
    """The account store could not answer, or holds no such account; no verdict on access."""


class LocalOwnerDirectory:
    """Identity and admission for accounts, read fresh from the database."""

    def __init__(self, accounts: LocalAccountRepository) -> None:
        self._accounts = accounts

    async def _account(self, user_id: str) -> Any:
        try:
            return await self._accounts.get_account(user_id)
        except Exception as exc:
            logger.warning(
                "agent_local_directory_unavailable",
                exc_info=True,
                extra={"event": "agent_local_directory_unavailable"},
            )
            raise OwnerDirectoryError("account store unavailable") from exc

    async def agent_access(self, user_id: str) -> AgentAccess:
        """The account's current permissions; an unknown account holds none."""
        record = await self._account(user_id)
        permissions = permissions_for(record) if record is not None else []
        return AgentAccess.model_validate(
            {"allowed": bool(permissions), "permissions": permissions}
        )

    async def user_email(self, user_id: str) -> str:
        """The account's email, for Profile and team rosters."""
        record = await self._account(user_id)
        if record is None:
            raise OwnerDirectoryError("account not found")
        return str(record.email or "")

    async def user_name(self, user_id: str) -> str:
        """The name the account chose or signs in with.

        Never its phone number: a roster shows this to teammates.
        """
        record = await self._account(user_id)
        if record is None:
            raise OwnerDirectoryError("account not found")
        return str(record.user_name or record.login_name or "")

    async def account_standing(self, user_id: str) -> AccountStanding:
        """Whether the account may use Agent and, if not, why, for the admin team pages.

        Never an admission check: those ask :meth:`agent_access`.
        """
        record = await self._account(user_id)
        if record is None:
            raise OwnerDirectoryError("account not found")
        return account_standing(record)
