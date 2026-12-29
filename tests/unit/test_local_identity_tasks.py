"""Administrator mail leaves by the application's account mailer.

Found by the real-browser smoke: the background sender built a mailer of its
own, so a mailer installed on the application (the one preview, test sends
and every account notice use) never carried administrator mail.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent.accounts.delivery import DeliveryMailer
from cloud_agent.bootstrap import loops

pytestmark = pytest.mark.asyncio


async def test_the_broadcast_loop_uses_the_installed_mailer(monkeypatch):
    seen: list[object] = []

    async def loop(storage, mailer, **_kwargs):
        seen.append(mailer)

    monkeypatch.setattr(loops, "run_account_broadcasts", loop)
    [broadcasts] = [loop for loop in loops.MAIN_LOOPS if loop.name == "account_broadcast_task"]
    installed = object()
    for mailer in (installed, None):
        needs: Any = SimpleNamespace(storage=object(), mailer=mailer)
        await broadcasts.run(needs)
    assert seen[0] is installed
    assert isinstance(seen[1], DeliveryMailer)
