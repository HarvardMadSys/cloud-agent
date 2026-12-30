"""An account's token is used only at the address it was entered for."""

from __future__ import annotations

import httpx
import pytest
from tests.support.audit import BY_ADMIN
from tests.support.saved_settings import adopt_settings

from cloud_agent.domain.configuration import Edit
from cloud_agent.ports.errors import StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute.cloudlab import CloudLabProvider
from cloud_agent.providers.compute.compute_config import cloudlab_api_url
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_HOME = "https://portal.example.org/v1"
_OTHER = "https://other.example.org/v1"


@pytest.fixture(name="account")
def _account(host_pool_db, host_pool_store, monkeypatch):
    return _Account(host_pool_db, host_pool_store, monkeypatch)


class _Account:
    """One CloudLab account, and the address that an administrator saves."""

    def __init__(self, db, store, monkeypatch) -> None:
        self.db, self.store, self.repo = db, store, store.compute_resources
        self._monkeypatch = monkeypatch
        self.secrets = ComputeSecretStore(self.repo, key="x" * 32)
        self.sent: list[tuple[str, str]] = []

        def answer(request: httpx.Request) -> httpx.Response:
            self.sent.append((str(request.url), request.headers["X-Api-Token"]))
            return httpx.Response(200, json={"experiments": []})

        self.provider = CloudLabProvider(
            api_url=cloudlab_api_url,
            resolver=self.secrets,
            client=httpx.AsyncClient(transport=httpx.MockTransport(answer)),
        )

    async def address(self, value: str, *, known: bool = True) -> None:
        """Save it; not ``known`` is a process that has not read the settings since."""
        settings = self.store.settings
        await settings.seed_settings({})
        await self.store.configuration.save(
            [Edit("application", {"compute.cloudlab_api_url": value})], **BY_ADMIN
        )
        if known:
            adopt_settings(self._monkeypatch, (await settings.read_settings())[1])

    async def enter(self, *, revision: int | None = None, status="verified"):
        return await self.repo.save_connection(
            connection_id="lab",
            name="lab",
            provider_id="cloudlab",
            configuration={},
            secret_ciphertext=self.secrets.encrypt("lab", "cloudlab", "token"),
            masked_summary="API token configured",
            status=status,
            entered=True,
            expected_revision=revision,
        )

    async def server(self) -> None:
        """One that was added with the account."""
        request = "00000000-0000-4000-8000-000000000001"
        await self.repo.create_allocation_operation(
            request_id=request,
            fingerprint=request,
            kind="acquire",
            allocation={
                "name": "server",
                "provider_id": "cloudlab",
                "mode": "attach",
                "connection_id": "lab",
            },
            parameters={},
            requested_by="admin",
        )

    async def statuses(self) -> set[str]:
        """Its status wherever it is read, with that of its server."""
        [listed] = await self.repo.list_connections()
        [allocation] = await self.repo.list_allocations()
        one = await self.repo.get_allocation(allocation["id"])
        account = await self.repo.get_connection("lab")
        return {
            listed["status"],
            account["status"],
            allocation["connection_status"],
            one["connection_status"],
        }


async def test_the_token_goes_only_to_the_address_it_was_entered_for(account):
    await account.address(_HOME)
    await account.enter()
    await account.server()
    await account.provider.validate_connection("lab")
    assert await account.statuses() == {"verified"}

    account.sent.clear()
    await account.address(_OTHER)
    assert await account.statuses() == {"needs_token"}
    with pytest.raises(ProviderError) as refused:
        await account.provider.validate_connection("lab")
    assert refused.value.code == "credential_address_changed"
    assert "another CloudLab API address" in str(refused.value)
    assert not refused.value.retryable
    assert account.sent == []

    # The way back needs nothing, also where the address is written in another way.
    await account.address("https://Portal.Example.org:443/v1/")
    assert await account.statuses() == {"verified"}
    await account.provider.validate_connection("lab")
    assert [token for _, token in account.sent] == ["token"]


async def test_the_token_entered_again_is_for_the_address_of_now(account):
    await account.address(_HOME)
    saved = await account.enter()
    await account.server()
    await account.address(_OTHER)
    again = await account.enter(revision=saved["revision"])
    assert (again["entered_for"], again["status"]) == (_OTHER, "verified")
    assert await account.statuses() == {"verified"}
    await account.provider.validate_connection("lab")
    assert [url.startswith(_OTHER) for url, _ in account.sent] == [True]


async def test_the_address_is_the_saved_one_also_before_this_process_has_read_it(account):
    await account.address(_HOME)
    await account.address(_OTHER, known=False)
    saved = await account.enter()
    assert (saved["entered_for"], saved["status"]) == (_OTHER, "verified")
    await account.address(_HOME, known=False)
    again = await account.enter(revision=saved["revision"])
    assert again["entered_for"] == _HOME


async def test_an_account_that_needs_its_token_is_reported_once_for_an_address(account):
    async def reported() -> list[str]:
        """The names, and the same again until the alert was delivered."""
        rows = await account.repo.accounts_to_report(["lab"])
        assert await account.repo.accounts_to_report(["lab"]) == rows
        for row in rows:
            await account.repo.account_reported(connection_id=row["id"], address=row["address"])
        return [row["name"] for row in rows]

    await account.address(_HOME)
    saved = await account.enter()
    assert await reported() == []
    await account.address(_OTHER)
    # Nothing depends on it.
    assert await account.repo.accounts_to_report([]) == []
    assert await reported() == ["lab"]
    assert await reported() == []

    # Good again, and then not.
    await account.address(_HOME)
    assert await reported() == []
    await account.address(_OTHER)
    assert await reported() == ["lab"]

    await account.enter(revision=saved["revision"])
    assert await reported() == []
    # While CloudLab is off nothing is asked.
    await account.address("")
    assert await reported() == []
    # The saved address counts, also before this process has read it.
    await account.address(_HOME, known=False)
    assert await reported() == ["lab"]


async def test_what_the_provider_said_of_the_account_is_kept(account):
    await account.address(_HOME)
    saved = await account.enter()
    await account.server()
    await account.repo.reject_connection(connection_id="lab", revision=saved["revision"])
    await account.address(_OTHER)
    assert await account.statuses() == {"needs_token"}
    # A new name is no new token, and says nothing of either.
    renamed = await account.repo.save_connection(
        connection_id="lab",
        name="renamed",
        provider_id="cloudlab",
        configuration={},
        secret_ciphertext=saved["secret_ciphertext"],
        masked_summary="",
        status=None,
        expected_revision=saved["revision"],
    )
    assert (renamed["entered_for"], renamed["status"]) == (_HOME, "needs_token")
    await account.address(_HOME)
    assert await account.statuses() == {"rejected"}


async def test_an_account_without_an_address_needs_its_token_once_one_is_set(account):
    await account.address("")
    await account.enter(status="unverified")
    await account.server()
    # CloudLab is off, so nothing is asked.
    assert await account.statuses() == {"unverified"}
    await account.address(_HOME)
    assert await account.statuses() == {"needs_token"}
    with pytest.raises(ProviderError, match="not known which CloudLab API address"):
        await account.provider.validate_connection("lab")
    assert account.sent == []


async def test_auto_scaling_is_not_turned_on_with_a_token_for_another_address(account):
    await account.address(_HOME)
    await account.enter()
    await account.address(_OTHER)
    async with account.db.acquire() as conn:
        with pytest.raises(StorageConflict, match="autoscaling_connection_unverified"):
            await account.repo._require_verified_connections(conn, ("lab", "cloudlab"))
