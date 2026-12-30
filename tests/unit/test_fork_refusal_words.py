"""Every refusal the store raises for a Fork reaches its owner in words (#801)."""

from __future__ import annotations

from typing import get_args

from cloud_agent.application.turns import session_fork
from cloud_agent.domain.session_fork import ForkRefusalCode, ForkRefused


def test_every_store_refusal_has_the_owners_words() -> None:
    assert set(session_fork._PREPARE_REFUSALS) == set(get_args(ForkRefusalCode))


def test_a_refusal_reads_as_its_code() -> None:
    refused = ForkRefused("host_removed")
    assert isinstance(refused, ValueError)
    assert refused.code == "host_removed"
    assert str(refused) == "host_removed"
