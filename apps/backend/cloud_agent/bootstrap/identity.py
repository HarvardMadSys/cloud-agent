"""The account system, checked and bound before anything else runs."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    import asyncpg
    from fastapi import FastAPI

    from cloud_agent.storage.assembly import Storage


async def bind_identity_source(pool: asyncpg.Pool) -> None:
    """Refuse a configuration the account system cannot serve."""
    from cloud_agent.accounts.config import check_local_configuration

    check_local_configuration()
    _check_model_connection_key()
    await _announce_setup(pool)


async def _announce_setup(pool: asyncpg.Pool) -> None:
    """Log the first-run setup code while no administrator exists; never stop startup."""
    from cloud_agent.accounts.setup import announce_setup_code
    from cloud_agent.logging_utils import get_logger
    from cloud_agent.storage.assembly import Storage

    try:
        await announce_setup_code(Storage(pool).local_accounts)
    except Exception:
        get_logger(__name__).warning(
            "agent_local_setup_unavailable",
            exc_info=True,
            extra={"event": "agent_local_setup_unavailable"},
        )


def _check_model_connection_key() -> None:
    """Refuse to start where owners' connection keys, needed by every task, cannot be stored."""
    from cloud_agent.accounts.config import LocalAuthNotConfigured
    from cloud_agent.application.model_connections import model_connection_cipher
    from cloud_agent.crypto.credential_cipher import CredentialCipherError

    try:
        model_connection_cipher()
    except CredentialCipherError:
        raise LocalAuthNotConfigured(
            "The saved settings hold no user credential encryption key, under which personal "
            "model connection keys are stored. AGENT_SOURCE_CONTROL_ENCRYPTION_KEY is imported "
            "only into a database without saved settings: if this one is new, delete the row in "
            "agent_settings and start again"
        ) from None


def attach_owner_directory(app: FastAPI, storage: Storage) -> None:
    """Answer identity and admission from this database."""
    from cloud_agent.accounts.directory import LocalOwnerDirectory

    app.state.owners = LocalOwnerDirectory(storage.local_accounts)


def account_tasks(
    storage: Storage, *, mailer: Any = None
) -> list[tuple[str, Callable[[], Coroutine[Any, Any, None]]]]:
    """The account system's background loops, by task name.

    Administrator mail leaves by ``mailer``, or by the transport the settings select.
    """
    from cloud_agent.accounts.delivery import DeliveryMailer
    from cloud_agent.workers.account_access import run_account_access_enforcement
    from cloud_agent.workers.account_broadcasts import run_account_broadcasts
    from cloud_agent.workers.running_turn_exceptions import run_running_turn_exceptions

    return [
        ("account_access_task", partial(run_account_access_enforcement, storage)),
        (
            "account_broadcast_task",
            partial(run_account_broadcasts, storage, mailer or DeliveryMailer()),
        ),
        ("running_turn_exceptions_task", partial(run_running_turn_exceptions, storage)),
    ]
