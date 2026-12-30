"""Who an owner is and whether they may use Agent, answered from this database.

Every owner check reads the account fresh, with no cache, so an administrator's change governs the
next request, claim and round.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from cloud_agent.domain.accounts import permissions_for
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Iterable

    from cloud_agent.domain.accounts import AccountRecord

logger = get_logger(__name__)


class _AccountReader(Protocol):
    """What the directory reads: ``Storage.local_accounts``."""

    async def get_account(self, account_id: str) -> AccountRecord | None: ...

    async def get_accounts(self, account_ids: list[str]) -> list[AccountRecord]: ...


class OwnerDirectoryError(Exception):
    """The account store could not answer, or holds no such account; no verdict on access."""


def access_of(record: AccountRecord | None) -> AgentAccess:
    """The permissions an account as just read holds; an unknown account holds none."""
    permissions = permissions_for(record) if record is not None else []
    return AgentAccess.model_validate({"allowed": bool(permissions), "permissions": permissions})


class LocalOwnerDirectory:
    """Identity and admission for accounts, read fresh from the database."""

    def __init__(self, accounts: _AccountReader) -> None:
        self._accounts = accounts

    @staticmethod
    async def _read[T](reading: Awaitable[T]) -> T:
        try:
            return await reading
        except Exception as exc:
            logger.warning(
                "agent_local_directory_unavailable",
                exc_info=True,
                extra={"event": "agent_local_directory_unavailable"},
            )
            raise OwnerDirectoryError("account store unavailable") from exc

    async def agent_access(self, user_id: str) -> AgentAccess:
        """The account's current permissions; an unknown account holds none."""
        return access_of(await self._read(self._accounts.get_account(user_id)))

    async def user_email(self, user_id: str) -> str:
        """The account's email, for Profile and team rosters."""
        record = await self._read(self._accounts.get_account(user_id))
        if record is None:
            raise OwnerDirectoryError("account not found")
        return str(record.email or "")

    async def accounts(self, user_ids: Iterable[str]) -> dict[str, AccountRecord]:
        """The accounts of the people on one page, read together; a missing one is left out.

        Never an admission check: those ask :meth:`agent_access`.
        """
        records = await self._read(self._accounts.get_accounts(list(user_ids)))
        return {record.id: record for record in records}
