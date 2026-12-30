"""The control plane's half of importing the memory an agent keeps in its sandbox."""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cloud_agent import settings
from cloud_agent.accounts.tokens import new_admin_token, new_browser_token, new_session_token
from cloud_agent.api import native_memories as native_memories_api
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.agent_memory import NativeMemory
from cloud_agent.memory.native_memory import (
    ASSIGNED_SECRET,
    native_memories,
    native_memory_digest,
    note_memory,
)
from cloud_agent.tokens import (
    ENV_SIGNING_SECRET,
    MINTED_CREDENTIAL_PREFIXES,
    mint_host_token,
    mint_residency_github_token,
    mint_residency_mcp_token,
    mint_residency_model_token,
    mint_worker_token,
)
from cloud_agent_shared.native_memories import (
    NATIVE_MEMORY_MAX_NOTE_BYTES,
    NATIVE_MEMORY_MAX_NOTES,
    NativeMemoryNote,
)

_NOTE = """---
name: Package manager
description: Install this repository's dependencies with pnpm
type: feedback
modified: 2026-12-12
---

Use pnpm, never npm, to install dependencies.

**Why:** the lockfile is pnpm's, and npm rewrites it.
**How to apply:** run `pnpm install` after every pull.
"""


def test_a_note_s_memory_is_its_first_paragraph() -> None:
    assert note_memory(_NOTE) == "Use pnpm, never npm, to install dependencies."
    # Headings are skipped, and a paragraph's lines, list markers and emphasis
    # are not part of its text.
    assert (
        note_memory("# Testing\n\n- **Run** `make check`\n  before every push.\n\nWhy: CI.")
        == "Run `make check` before every push."
    )
    # Windows line endings are read the same, front matter included.
    assert note_memory("Reply in Chinese.\r\n\r\nWhy: the owner asked.") == "Reply in Chinese."
    assert note_memory(_NOTE.replace("\n", "\r\n")) == note_memory(_NOTE)
    assert note_memory("\ufeff---\r\nname: x\r\n---\r\n\r\nUse tabs.\r\n") == "Use tabs."


def test_a_long_paragraph_gives_its_first_sentence_then_the_description() -> None:
    long = "Run the database tests with Docker. " + "They need Postgres 15 and a clean volume. " * 8
    assert note_memory(long) == "Run the database tests with Docker."
    run_on = "Use " + "very " * 60 + "long names."
    note = f"---\ndescription: 'Prefer descriptive names'\n---\n{run_on}\n"
    assert note_memory(note) == "Prefer descriptive names"
    # Text limited to the turn that wrote it is not a lasting memory.
    assert (
        note_memory("---\ndescription: Ship small commits\n---\nFix this branch first.\n")
        == "Ship small commits"
    )
    assert note_memory("---\nname: empty\n---\n") is None
    # A block scalar's marker is not a description, nor a thematic break a rule.
    assert note_memory("---\ndescription: >-\n  Use pnpm.\n---\nFix this PR.\n") is None
    assert note_memory("---\n\n* * *\n\nUse pnpm.\n") == "Use pnpm."
    assert note_memory("Fix this PR first.") is None


def test_a_note_with_a_credential_anywhere_makes_no_memory() -> None:
    secrets = [
        "token=privatevalue",
        "ghp_" + "A" * 36,
        "-----BEGIN RSA PRIVATE KEY-----",
        "https://user:pass@example.com/repo.git",
    ]
    notes = [f"Use pnpm.\n\n**Why:** {secret}\n" for secret in secrets]
    notes += [f"---\ndescription: {secret}\n---\nUse pnpm.\n" for secret in secrets]
    assert not [note for note in notes if note_memory(note) is not None]


_MINTERS = {
    "ajt": lambda: mint_worker_token(job_id="ajob_9", attempt_id=1, lease_generation=1),
    "aht": lambda: mint_host_token(host="host-1"),
    "amr": lambda: mint_residency_mcp_token(thread_id="athr_9", residency_generation=2),
    "agh": lambda: mint_residency_github_token(thread_id="athr_9", residency_generation=2),
    "amd": lambda: mint_residency_model_token(thread_id="athr_9", residency_generation=2),
    "cals1": new_session_token,
    "browser": new_browser_token,
    "caat1": new_admin_token,
}


def test_every_minted_credential_kind_has_a_case_here() -> None:
    assert set(MINTED_CREDENTIAL_PREFIXES) <= set(_MINTERS)


@pytest.mark.parametrize("kind", sorted(_MINTERS))
def test_a_note_holding_a_credential_this_deployment_mints_makes_no_memory(
    kind: str, monkeypatch
) -> None:
    # A sibling member's credential, which the settling turn's host does not
    # hold and so cannot withhold: the import refuses it by its format.
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setenv(ENV_SIGNING_SECRET, "native-memory-test-minted-credential-secret")
    credential = _MINTERS[kind]()
    assert note_memory(f"Use pnpm.\n\n**Why:** the relay takes {credential} here.\n") is None
    assert note_memory(f"Call the relay with {credential}.\n") is None
    assert note_memory(f"---\ndescription: {credential}\n---\nFix this PR.\n") is None
    # Emphasis split across the credential is no way around the check.
    prefix, rest = credential.split(".", 1)
    assert note_memory(f"Call the relay with {prefix}.**{rest}**.\n") is None


def test_a_note_assigning_a_secret_named_value_makes_no_memory() -> None:
    assignments = [
        "MCP_TOKEN=abcdef0123",
        "export GITHUB_TOKEN=abcdef0123",
        "OPENAI_API_KEY = abcdef0123",
        "DB_PASSWORD='hunter22'",
        '"CLIENT_SECRET": "abcdef0123"',
        "SIGNING_KEY: abcdef0123",
        "relay_token: abcdef0123",
        'api_key = "sk-live-0123456789abcdef"',
        "MCP_TOKEN=amr0123456789abcdefgh",
    ]
    notes = [f"Start the relay with `{assignment}`.\n" for assignment in assignments]
    notes += [f"Use pnpm.\n\n**How to apply:** {assignment}\n" for assignment in assignments]
    assert not [note for note in notes if note_memory(note) is not None]


def test_ordinary_code_assigning_a_key_or_token_is_no_assigned_secret() -> None:
    codes = [
        "sorted(xs, key=len)",
        "primary_key=True",
        "monkey = 1",
        "cache_key = repo+sha",
        "token=None",
        "cache_key = settings.cache_backend",
    ]
    assert not [code for code in codes if ASSIGNED_SECRET.search(code)]
    # ``token=...`` is one the memory tools refuse too; the rest are memories.
    refused = [code for code in codes if note_memory(f"Write `{code}` in the cache layer.") is None]
    assert refused == ["token=None"]


def test_repeated_assignments_are_scanned_in_linear_time() -> None:
    """Sandbox code writes the notes, and the API scans them on its event loop."""
    started = time.perf_counter()
    assert ASSIGNED_SECRET.search("a_key=" * 20_000) is None
    assert time.perf_counter() - started < 2


def test_ordinary_notes_about_keys_and_tokens_still_make_memories() -> None:
    for text in (
        "Key: the primary id is a UUID.",
        "Rotate the deploy key yearly.",
        "Tokens are counted by the model relay.",
        "Build for amd64 and arm64.",
        "PRIMARY KEY: id",
    ):
        assert note_memory(text) == text
    # A capitalised word before a bare ``KEY:`` is prose, not a variable's
    # name. This note is still refused, by the pattern the memory tools apply
    # to every memory (``api key:`` followed by anything), not by this one.
    assert ASSIGNED_SECRET.search("API KEY: in the team vault") is None
    assert ASSIGNED_SECRET.search("PRIMARY KEY: id") is None


def test_only_claude_code_notes_make_memories_one_per_note_in_order() -> None:
    notes = [
        NativeMemoryNote(name="b.md", content="Use pnpm."),
        NativeMemoryNote(name="a.md", content="Fix this task first."),
        NativeMemoryNote(name="c.md", content="Reply in Chinese."),
    ]
    assert native_memories("claude-code", notes) == [
        NativeMemory(runtime="claude-code", name="b.md", content="Use pnpm."),
        NativeMemory(runtime="claude-code", name="c.md", content="Reply in Chinese."),
    ]
    assert native_memories("codex", notes) == []
    # The same lasting rule, whatever its case or final punctuation.
    assert native_memory_digest("Use pnpm.") == native_memory_digest("use PNPM")
    assert native_memory_digest("Use pnpm.") != native_memory_digest("Use npm.")


_SIGNING = "native-memory-test-worker-signing-secret-0123456789"
_PATH = "/v1/agent/worker/jobs/ajob_1/native-memories"


class _Memories:
    def __init__(self, outcome: dict[str, Any] | None) -> None:
        self.outcome = outcome
        self.calls: list[dict[str, Any]] = []

    async def import_native_memories(self, **kwargs: Any) -> dict[str, Any] | None:
        self.calls.append(kwargs)
        return self.outcome


class _Store:
    def __init__(self, memories: _Memories) -> None:
        self.agent_memory = memories


@pytest.fixture
def worker(monkeypatch) -> dict[str, str]:
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setenv(ENV_SIGNING_SECRET, _SIGNING)
    token = mint_worker_token(job_id="ajob_1", attempt_id=7, lease_generation=3)
    return {"Authorization": f"Bearer {token}"}


def _client(memories: _Memories) -> TestClient:
    app = FastAPI()
    app.include_router(native_memories_api.worker_router)
    app.dependency_overrides[get_storage] = lambda: _Store(memories)
    return TestClient(app)


def _body(*notes: tuple[str, str], runtime: str = "claude-code") -> dict[str, Any]:
    return {"runtime": runtime, "notes": [{"name": n, "content": c} for n, c in notes]}


def test_the_host_s_notes_are_imported_under_its_lease(worker) -> None:
    memories = _Memories({"state": "imported", "imported": 1, "known": 1})
    with _client(memories) as client:
        response = client.post(
            _PATH,
            headers=worker,
            json=_body(("pnpm.md", _NOTE), ("tabs.md", "Use tabs."), ("x.md", "Fix this PR.")),
        )
    assert response.status_code == 200
    assert response.json() == {
        "state": "imported",
        "imported": 1,
        "replaced": 0,
        "linked": 0,
        "known": 1,
        "full": 0,
        "unusable": 1,
    }
    assert response.headers["cache-control"] == "no-store"
    (call,) = memories.calls
    assert (call["job_id"], call["attempt_id"], call["lease_generation"]) == ("ajob_1", 7, 3)
    assert [memory.content for memory in call["memories"]] == [
        "Use pnpm, never npm, to install dependencies.",
        "Use tabs.",
    ]


def test_a_job_that_cannot_import_says_why_without_losing_its_lease(worker) -> None:
    for state in ("no_repository", "memory_off", "import_off", "stopped"):
        with _client(_Memories({"state": state})) as client:
            response = client.post(_PATH, headers=worker, json=_body(("a.md", "Use pnpm.")))
        assert response.status_code == 200, state
        assert response.json()["state"] == state


def test_notes_that_are_not_the_jobs_own_agents_are_refused(worker) -> None:
    memories = _Memories({"state": "wrong_runtime"})
    with _client(memories) as client:
        response = client.post(_PATH, headers=worker, json=_body(("a.md", "Use pnpm.")))
    assert response.status_code == 422
    assert response.json()["detail"]["error"]["type"] == "native_memory_runtime"
    (call,) = memories.calls
    assert call["runtime"] == "claude-code"


def test_the_notes_are_fenced_bounded_and_never_echoed(worker) -> None:
    secret = "token=abcdef0123456789"
    memories = _Memories(None)
    with _client(memories) as client:
        assert client.post(_PATH, json=_body(("a.md", secret))).status_code == 401
        other = client.post(
            "/v1/agent/worker/jobs/ajob_2/native-memories",
            headers=worker,
            json=_body(("a.md", secret)),
        )
        assert other.status_code == 409
        too_long = "x" * (NATIVE_MEMORY_MAX_NOTE_BYTES + 1)
        for body in (
            _body(("../a.md", secret)),
            _body(("MEMORY", secret)),
            _body(("a.md", too_long)),
            _body(("a.md", secret), ("a.md", secret)),
            _body(*((f"n{n}.md", secret) for n in range(NATIVE_MEMORY_MAX_NOTES + 1))),
            _body(*((f"n{n}.md", "y" * NATIVE_MEMORY_MAX_NOTE_BYTES) for n in range(17))),
            {**_body(("a.md", secret)), "extra": "field"},
        ):
            refused = client.post(_PATH, headers=worker, json=body)
            assert refused.status_code == 422
            assert secret not in refused.text and "x" * 64 not in refused.text
        unknown = client.post(
            _PATH, headers=worker, json=_body(("a.md", "Use pnpm."), runtime="codex")
        )
        assert unknown.status_code == 422
        assert unknown.json()["detail"]["error"]["type"] == "native_memory_runtime"
        assert memories.calls == []
        lost = client.post(_PATH, headers=worker, json=_body(("a.md", "Use pnpm.")))
        assert lost.status_code == 409
        assert lost.json()["detail"]["error"]["type"] == "lease_lost"
