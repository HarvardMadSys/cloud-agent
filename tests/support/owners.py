"""Accounts, sessions and model connections for server tests without a database.

- :class:`FakeOwners`, the account directory (``app.state.services.owners``), whose
  answers a test sets per account;
- :class:`SessionAccounts`, what a session lookup reads, so a real cookie or
  bearer authenticates through the real dependencies;
- :class:`FakeConnections`, what admission reads, with one verified connection
  per owner.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.accounts import tokens
from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.application.models.model_connections import model_connection_cipher
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.account_records import BrowserAccount, BrowserState
from cloud_agent.domain.accounts import AccountRecord
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent_shared.model_connections import (
    PROTOCOLS,
    ModelConnectionAccess,
    runtime_protocol,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The account key session hashes are derived under in these tests.
SESSION_SECRET = "owner-session-secret-for-tests-0123456789"

#: The connection every owner has unless a test removes it.
CONNECTION_ID = "mconn_" + "0" * 32
#: The model that connection lists and has verified for every Agent.
CONNECTION_MODEL = "provider-model"
#: Everything that connection lists, each verified on every API.
CONNECTION_MODELS = (CONNECTION_MODEL, "glm-5.1", "qwen-next", "m")
#: The connection's provider key: plainly a test value.
TEST_PROVIDER_KEY = "sk-test-owner-provider-key-0001"


def use_session_secret(monkeypatch: Any) -> None:
    """Make account session hashing usable in this test."""
    monkeypatch.setenv("AGENT_LOCAL_SESSION_SECRET", SESSION_SECRET)


def account_record(
    user_id: str,
    *,
    admin: bool = False,
    approved: bool = True,
    status: str = "active",
    email: str | None = None,
) -> AccountRecord:
    """An account in the state a test names: verified, and approved unless told otherwise."""
    return AccountRecord(
        id=user_id,
        email=email if email is not None else f"{user_id}@example.org",
        email_verified=True,
        status=status,  # type: ignore[arg-type]
        is_admin=admin,
        version=1,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        admission_status="approved" if approved else "pending",  # type: ignore[arg-type]
        purpose="",
        review_reason=None,
        submitted_at=None,
        reviewed_at=None,
        identity_verified=True,
        email_proven=True,
    )


@dataclass
class FakeOwners:
    """The account directory, answering from what a test set.

    An account absent from ``permissions`` holds ``agent.use``. ``unavailable``
    accounts cannot sign in, and ``outage`` makes every read fail.
    """

    permissions: dict[str, list[str]] = field(default_factory=dict)
    unavailable: set[str] = field(default_factory=set)
    emails: dict[str, str] = field(default_factory=dict)
    outage: bool = False
    asked: list[str] = field(default_factory=list)

    def grant(self, user_id: str, *permissions: str) -> None:
        """Set exactly what ``user_id`` holds now."""
        self.permissions[user_id] = list(permissions)

    def _check(self, user_id: str) -> None:
        self.asked.append(user_id)
        if self.outage:
            raise OwnerDirectoryError("account store unavailable")

    async def agent_access(self, user_id: str) -> AgentAccess:
        """The account's current permissions; an ``unavailable`` one holds none."""
        self._check(user_id)
        held = [] if user_id in self.unavailable else self.permissions.get(user_id, ["agent.use"])
        return AgentAccess(allowed=bool(held), permissions=held)

    async def user_email(self, user_id: str) -> str:
        """The account's email."""
        self._check(user_id)
        return self.emails.get(user_id, f"{user_id}@example.org")

    async def accounts(self, user_ids: Iterable[str]) -> dict[str, AccountRecord]:
        """The accounts of the people on one page."""
        found = {}
        for user_id in user_ids:
            self._check(user_id)
            found[user_id] = account_record(user_id, email=self.emails.get(user_id))
        return found


class SessionAccounts:
    """The account-store reads a session lookup makes, in memory."""

    def __init__(self) -> None:
        """Start with no account and no browser."""
        self.accounts: dict[str, AccountRecord] = {}
        self._browsers: dict[bytes, str] = {}

    def add(self, user_id: str, **record: Any) -> AccountRecord:
        """Create (or replace) ``user_id``'s account without signing it in."""
        self.accounts[user_id] = account_record(user_id, **record)
        return self.accounts[user_id]

    def sign_in(self, user_id: str, **record: Any) -> str:
        """Create (or replace) ``user_id``'s account and return a live browser for it."""
        self.accounts[user_id] = account_record(user_id, **record)
        token = tokens.new_browser_token()
        self._browsers[tokens.browser_hash(token)] = user_id
        return token

    def revoke_all(self) -> None:
        """End every browser, as a sign-out or a password change does."""
        self._browsers.clear()

    async def browser_state(self, browser_hash: bytes) -> BrowserState | None:
        """The browser ``browser_hash`` names, its account active as it is now."""
        user_id = self._browsers.get(browser_hash)
        if user_id is None or user_id not in self.accounts:
            return None
        member = BrowserAccount(
            account=self.accounts[user_id], session_id="sess-" + user_id, session_live=True
        )
        return BrowserState(id="browser-" + user_id, active_account_id=user_id, accounts=[member])

    async def get_account(self, user_id: str) -> AccountRecord | None:
        """The account as it is now."""
        return self.accounts.get(user_id)


class CountedAccounts(SessionAccounts):
    """The same store, noting each account read that a request makes."""

    def __init__(self) -> None:
        """Start with no account, no browser and no read."""
        super().__init__()
        self.reads: list[str] = []

    async def browser_state(self, browser_hash: bytes) -> BrowserState | None:
        """The browser, noted as one read."""
        self.reads.append("browser_state")
        return await super().browser_state(browser_hash)

    async def get_account(self, user_id: str) -> AccountRecord | None:
        """The account, noted as one read."""
        self.reads.append("get_account")
        return await super().get_account(user_id)


#: One store per test process, for fakes assembled inline. Its tokens are
#: random, so tests never share one.
SESSIONS = SessionAccounts()


class DirectorySessions:
    """:data:`SESSIONS`, whose accounts hold what a test's directory says they do.

    The caller's access is read with the session, so that read asks ``agent_access`` of the
    directory, which then has seen every account whose access a request read.
    """

    def __init__(self, directory: Any) -> None:
        """Read what each account holds from ``directory``, which a test may replace."""
        self.directory = directory

    async def browser_state(self, browser_hash: bytes) -> BrowserState | None:
        """The browser, its account approved only while the directory allows it."""
        browser = await SESSIONS.browser_state(browser_hash)
        if browser is None:
            return None
        [member] = browser.accounts
        access = await self.directory.agent_access(member.account.id)
        status = "approved" if access.allowed else "revoked"
        account = replace(member.account, admission_status=status)
        return replace(browser, accounts=[replace(member, account=account)])


def connection_row(
    user_id: str,
    *,
    connection_id: str = CONNECTION_ID,
    models: tuple[str, ...] = CONNECTION_MODELS,
    enabled: bool = True,
) -> dict[str, Any]:
    """A connection whose every model is verified on every API, at revision 1."""
    supported = {"protocols": {protocol: {"status": "supported"} for protocol in PROTOCOLS}}
    row: dict[str, Any] = {
        "id": connection_id,
        "user_id": user_id,
        "name": "My provider",
        "base_url": "https://provider.example/v1",
        "models": list(models),
        "enabled": enabled,
        "deleted_at": None,
        "config_revision": 1,
        "credential_revision": 1,
        "model_checks": {model: {**supported, "revision": 1} for model in models},
    }
    # Only a claim needs the key; admission reads the row without it.
    with contextlib.suppress(CredentialCipherError):
        row["api_key_ciphertext"] = model_connection_cipher().encrypt(TEST_PROVIDER_KEY)
    return row


class FakeConnections:
    """The connection-store read admission makes, in memory."""

    async def get_model_connection(
        self, *, user_id: str, connection_id: str
    ) -> dict[str, Any] | None:
        """The owner's connection, scoped to them."""
        return connection_row(user_id) if connection_id == CONNECTION_ID else None


def on_connection(body: dict[str, Any]) -> dict[str, Any]:
    """A job or message body that names the owner's verified connection.

    A body that names no model gets the connection's.
    """
    return {"model": CONNECTION_MODEL, "model_connection_id": CONNECTION_ID, **body}


def connection_access(runtime: str = "claude-code", **changes: Any) -> ModelConnectionAccess:
    """What a claim hands a host for a turn on the owner's connection, speaking ``runtime``'s API."""
    fields: dict[str, Any] = {
        "connection_id": CONNECTION_ID,
        "revision": 1,
        "base_url": "https://provider.example/v1",
        "protocol": runtime_protocol(runtime) or "chat_completions",
        "api_key": TEST_PROVIDER_KEY,
    }
    return ModelConnectionAccess(**{**fields, **changes})


def launch_connection(runtime: str = "claude-code") -> dict[str, str]:
    """A member launch's connection fields, as ``model_connection_launch`` gives them."""
    return connection_access(runtime).launch_fields()


def residency_connection(runtime: str = "claude-code") -> dict[str, Any]:
    """What a residency answer carries for a turn on :func:`connection_access`."""
    access = connection_access(runtime)
    return {
        "model_connection_revision": access.revision,
        "model_connection_plan": access.plan.identity,
    }
