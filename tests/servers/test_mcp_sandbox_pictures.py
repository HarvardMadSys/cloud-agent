"""The relay makes a picture smaller for the gateway of a chat's sandbox."""

from __future__ import annotations

import asyncio
import base64
import io
from typing import TYPE_CHECKING, Any

import pytest
from httpx import AsyncClient  # noqa: TC002
from PIL import Image
from tests.servers.test_mcp_relay_host import _HOST_URL, _residency_auth, _rpc
from tests.servers.test_mcp_sandbox_tools import (
    _secrets as _secrets,
    client as client,
    store as store,
)
from tests.unit.test_mcp_pictures import _encoded, _noise

from cloud_agent.mcp import runtime
from cloud_agent.mcp.host import McpHost
from cloud_agent.mcp.pictures import MAX_PICTURE_BYTES, Picture
from cloud_agent.mcp.sandbox_pictures import METHOD

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def built(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[McpHost]:
    host = McpHost()
    monkeypatch.setattr(runtime, "_HOST_INSTANCE", host)
    yield host
    await host.aclose()


async def _ask(client: AsyncClient, **params: Any) -> Any:
    response = await client.post(_HOST_URL, json=_rpc(METHOD, **params), headers=_residency_auth())
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_large_picture_comes_back_smaller(client: AsyncClient) -> None:
    large = _encoded(_noise(900, 700))
    assert len(large) > MAX_PICTURE_BYTES
    picture = (await _ask(client, data=large))["result"]["picture"]
    assert len(picture["data"]) <= MAX_PICTURE_BYTES
    assert picture["mimeType"] == "image/jpeg"
    with Image.open(io.BytesIO(base64.b64decode(picture["data"]))) as made:
        assert made.format == "JPEG"
        reduced = made.size != (900, 700)
    assert bool(picture["note"]) is reduced


async def test_what_is_no_picture_comes_back_as_none(client: AsyncClient) -> None:
    answer = await _ask(client, data="A" * (MAX_PICTURE_BYTES + 4))
    assert answer["result"] == {"picture": None}
    assert (await _ask(client, data=7))["error"]["code"] == -32602


async def test_only_a_member_is_served(client: AsyncClient) -> None:
    assert (await client.post(_HOST_URL, json=_rpc(METHOD, data="A"))).status_code == 401


async def test_a_chat_has_one_picture_in_the_lane_at_a_time(
    client: AsyncClient,
    built: McpHost,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running, most = 0, 0

    async def run(_data: str) -> Picture:
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.01)
        running -= 1
        return Picture("AAAA", "image/jpeg", (1, 1), (1, 1))

    monkeypatch.setattr(built._pictures, "run", run)
    await asyncio.gather(*(_ask(client, data="A" * (MAX_PICTURE_BYTES + 4)) for _ in range(4)))
    assert most == 1
