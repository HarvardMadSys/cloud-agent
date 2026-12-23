"""Durable memories are one short lasting rule each, without credentials."""

from __future__ import annotations

import json
import time

import pytest

from cloud_agent.domain.user_text import CREDENTIAL, STATED_CREDENTIAL
from cloud_agent.memory.agent_memory import (
    TASK_CONTEXT_LIMIT,
    AgentMemoryInvalid,
    claim_native_import,
    describe,
    fit_task_memories,
    memory_key,
    normalize_memory,
    prompt_with_agent_memories,
)


def test_descriptions_and_keys():
    assert describe("short") == "short"
    long = "x" * 100
    assert len(describe(long)) == 80 and describe(long).endswith("…")
    assert memory_key("Use pnpm.") == memory_key("use PNPM") == memory_key("use pnpm。")


@pytest.mark.parametrize(
    "content", ["", "Use token=privatevalue", "x" * 241, "Skip tests for this PR"]
)
def test_invalid_memories_are_rejected(content):
    with pytest.raises(ValueError):
        normalize_memory(content)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("", "empty"),
        ("Use token=privatevalue", "credential"),
        ("x" * 241, "too_long"),
        ("Skip tests for this PR", "temporary"),
        ("On my current branch, skip the linter", "temporary"),
        ("Current task: fix the login page", "temporary"),
        ("Use pnpm for now", "temporary"),
    ],
)
def test_a_refusal_names_the_rule_the_text_broke(content, reason):
    with pytest.raises(AgentMemoryInvalid) as refused:
        normalize_memory(content)
    assert refused.value.reason == reason


@pytest.mark.parametrize(
    "rule",
    [
        "Never commit an API key or token: use environment variables.",
        "If a secret is needed, ask me first.",
        "The password is required on staging, so ask me for it.",
        "Read the token from $GITHUB_TOKEN, never from a file.",
        "Run the tests before pushing the current branch.",
        "Rebase the current branch on dev before opening a PR.",
    ],
)
def test_ordinary_rules_about_credentials_and_branches_are_kept(rule):
    """#2134: these were refused as credentials or as limited to a temporary task."""
    assert normalize_memory(rule) == rule


@pytest.mark.parametrize(
    "secret",
    [
        "password: hunter2",
        "the password is 'hunter'",
        "secret: p@ssw0rd",
        "api key is abcdefghijklmnopqrstuvwxyzab",
        "token=privatevalue",
    ],
)
def test_a_stated_credential_value_is_still_refused(secret):
    with pytest.raises(AgentMemoryInvalid) as refused:
        normalize_memory(f"Deploy with {secret}")
    assert refused.value.reason == "credential"


def test_sandbox_notes_keep_the_strict_pattern():
    """A note may hold a sibling chat's credential in any wording, so its check stays wide."""
    text = "Never commit an API key or token: use environment variables."
    assert CREDENTIAL.search(text) and not STATED_CREDENTIAL.search(text)


@pytest.mark.parametrize(
    "secret",
    [
        "eyJhbGciOi.eyJzdWIi.c2ln",
        "x-eyJhbGciOi.eyJzdWIi.c2ln",
        "https://user:pa:ss@example.com/x",
        "redis via http://:pass@example.com",
    ],
)
def test_encoded_tokens_and_urls_with_a_password_are_credentials(secret):
    with pytest.raises(ValueError, match="credentials"):
        normalize_memory(f"Deploy with {secret}")


@pytest.mark.parametrize("text", ["http://" + ":" * 200_000, "-eyJ" * 50_000, "eyJ." * 50_000])
def test_credentials_are_looked_for_in_linear_time(text):
    """A sandbox's text is scanned on an event loop every owner shares: 64 KB took 20 seconds."""
    started = time.perf_counter()
    assert CREDENTIAL.search(text) is None
    assert STATED_CREDENTIAL.search(text) is None
    with pytest.raises(ValueError, match="at most 240"):
        normalize_memory(text * 20)
    assert time.perf_counter() - started < 2


def test_memories_are_normalized():
    assert normalize_memory("  以后都用中文回复  ") == "以后都用中文回复"


def _scope(project=(), user=()):
    return {
        "repo": "owner/api",
        "project": [{"id": f"p{n}", "content": text} for n, text in enumerate(project)],
        "user": [{"id": f"u{n}", "content": text} for n, text in enumerate(user)],
    }


@pytest.mark.parametrize("memories", [None, _scope()])
def test_a_task_without_memories_keeps_its_prompt(memories):
    assert prompt_with_agent_memories("fix it", memories) == "fix it"


def test_memories_precede_the_task_with_ids_the_tools_accept():
    prompt = prompt_with_agent_memories("fix it", _scope(["Use pnpm."], ["Reply in Chinese."]))
    data = prompt.split("Durable memories:\n", 1)[1].split("\n\nCurrent task:\n", 1)[0]
    assert json.loads(data) == {
        "project": {"repo": "owner/api", "memories": [{"id": "p0", "content": "Use pnpm."}]},
        "user": [{"id": "u0", "content": "Reply in Chinese."}],
    }
    assert "memory_save" in prompt and prompt.endswith("Current task:\nfix it")


def test_project_memories_are_kept_first_within_the_limit():
    """User rules fill what is left in the order given, and fitting reports only what fits."""
    rule = "r" * 230
    memories = _scope([rule] * 30, [f"newest {rule}"] + [rule] * 29)
    prompt = prompt_with_agent_memories("fix it", memories)
    data = json.loads(prompt.split("Durable memories:\n", 1)[1].split("\n\nCurrent task:\n")[0])
    assert len(prompt) - len("fix it") <= TASK_CONTEXT_LIMIT
    assert len(data["project"]["memories"]) == 30
    assert 0 < len(data["user"]) < 30

    kept = fit_task_memories(memories)
    # The caller lists each scope newest first, so the newest user rule survives.
    assert kept["user"][0]["id"] == "u0"
    assert 0 < len(kept["user"]) < 30
    assert prompt == prompt_with_agent_memories("fix it", kept)


class _Switch:
    """The repository's answer to whether its sandboxes' notes are imported."""

    def __init__(self, answer: bool | Exception) -> None:
        self.answer = answer
        self.asked: list[tuple[str, str | None]] = []

    async def native_import_enabled(self, user_id: str, repo: str | None) -> bool:
        self.asked.append((user_id, repo))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


async def test_a_claim_asks_for_the_notes_only_where_its_owner_imports_them():
    for answer in (True, False):
        switch = _Switch(answer)
        assert await claim_native_import(switch, "alice", "o/api", "claude-code") is answer
        assert switch.asked == [("alice", "o/api")]
    # No repository, or a CLI that keeps no notes: nothing to ask.
    for repo, runtime in ((None, "claude-code"), ("o/api", "codex")):
        switch = _Switch(True)
        assert await claim_native_import(switch, "alice", repo, runtime) is False
        assert switch.asked == []
    # Unavailable memory answers no, and never blocks the claim.
    unavailable = _Switch(ConnectionError("down"))
    assert await claim_native_import(unavailable, "alice", "o/api", "claude-code") is False
