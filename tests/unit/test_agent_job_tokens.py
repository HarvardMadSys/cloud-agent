"""Unit tests for per-attempt agent worker capability tokens.

What a worker token is refused for, by reason, is in
``tests/servers/test_machine_credential_refusals.py``.
"""

from __future__ import annotations

import pytest

from cloud_agent.tokens import (
    ENV_SIGNING_SECRET,
    InvalidAgentToken,
    mint_residency_mcp_token,
    mint_worker_token,
    parse_residency_mcp_token,
    parse_worker_token,
)
from cloud_agent_shared.shared_protocol import is_residency_mcp_credential


@pytest.fixture(autouse=True)
def _signing_secret(monkeypatch):
    monkeypatch.setenv(ENV_SIGNING_SECRET, "unit-test-secret")


def test_round_trip_preserves_the_fencing_triple():
    """A minted token parses back to exactly the triple it was bound to."""
    token = mint_worker_token(job_id="ajob_abc", attempt_id=7, lease_generation=3)
    assert parse_worker_token(token) == {
        "job_id": "ajob_abc",
        "attempt_id": 7,
        "lease_generation": 3,
    }


def test_tampering_with_claims_is_rejected():
    """Swapping the payload without re-signing fails verification."""
    token = mint_worker_token(job_id="ajob_abc", attempt_id=1, lease_generation=1)
    other = mint_worker_token(job_id="ajob_xyz", attempt_id=9, lease_generation=4)
    forged = ".".join([token.split(".")[0], other.split(".")[1], token.split(".")[2]])
    with pytest.raises(InvalidAgentToken):
        parse_worker_token(forged)


def test_a_residency_credential_names_the_residency_and_is_stable():
    """Every mint for one residency is the same credential, so a probe can match it."""
    token = mint_residency_mcp_token(thread_id="athr_1", residency_generation=4)
    assert token == mint_residency_mcp_token(thread_id="athr_1", residency_generation=4)
    assert token != mint_residency_mcp_token(thread_id="athr_1", residency_generation=5)
    assert is_residency_mcp_credential(token)
    assert parse_residency_mcp_token(token) == {"thread_id": "athr_1", "residency_generation": 4}


def test_residency_and_worker_credentials_do_not_parse_as_each_other():
    """Neither parser accepts the other's credential, whatever its signature."""
    residency = mint_residency_mcp_token(thread_id="athr_1", residency_generation=4)
    worker = mint_worker_token(job_id="ajob_1", attempt_id=1, lease_generation=1)
    assert not is_residency_mcp_credential(worker)
    with pytest.raises(InvalidAgentToken):
        parse_worker_token(residency)
    with pytest.raises(InvalidAgentToken):
        parse_residency_mcp_token(worker)
    # A worker payload re-signed under the residency prefix is still refused.
    _, payload, signature = worker.split(".")
    with pytest.raises(InvalidAgentToken):
        parse_residency_mcp_token(f"amr.{payload}.{signature}")


def test_a_tampered_residency_credential_is_rejected():
    token = mint_residency_mcp_token(thread_id="athr_1", residency_generation=4)
    prefix, _, signature = token.split(".")
    other = mint_residency_mcp_token(thread_id="athr_2", residency_generation=4).split(".")[1]
    with pytest.raises(InvalidAgentToken):
        parse_residency_mcp_token(f"{prefix}.{other}.{signature}")


@pytest.mark.parametrize(("thread_id", "generation"), [("", 1), ("athr_1", 0), ("athr_1", -1)])
def test_a_residency_credential_needs_a_thread_and_a_generation(thread_id, generation):
    with pytest.raises(ValueError):
        mint_residency_mcp_token(thread_id=thread_id, residency_generation=generation)
