"""Durable memories are one short lasting rule each, without credentials."""

from __future__ import annotations

import json
import random
import time
from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent.domain.user_text import CREDENTIAL, holds_typed_credential
from cloud_agent.memory import agent_memory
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
    with pytest.raises(AgentMemoryInvalid):
        normalize_memory(content)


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
    with pytest.raises(AgentMemoryInvalid, match="credentials"):
        normalize_memory(f"Deploy with {secret}")


@pytest.mark.parametrize(
    "rule",
    [
        "Never commit an API key or token: use environment variables.",
        "Never commit an API key: use `OPENAI_API_KEY`.",
        "Don\u2019t print a password: mask it first.",
        "If a secret is needed, ask me first.",
        "If a token is required, use the one in the secret manager.",
        "When the token is missing, stop and tell me.",
        "Never write the password: ask for it if the secret is unset.",
    ],
)
def test_an_owners_rule_may_name_a_credential_without_a_value(rule):
    assert normalize_memory(rule, by_owner=True) == rule
    # What an agent writes by itself keeps the stricter check.
    with pytest.raises(AgentMemoryInvalid) as refused:
        normalize_memory(rule)
    assert refused.value.reason == "credential"


@pytest.mark.parametrize(
    "text",
    [
        "Use token=privatevalue",
        "The staging password is swordfish",
        "The staging password is not hard, it is swordfish",
        "If a password is needed: swordfish",
        "If a password is needed, use hunter2",
        "If a password is needed, use swordfish",
        "If a password is needed, use the swordfish",
        "If a token is missing, use abcdefghijklmnopqrstuvwx",
        "If a token is missing, use QWxhZGRpbjpvcGVu",
        "If a token is missing, use `swordfish`",
        "If a password is needed, try 482913",
        "Never share the password: swordfish",
        "Never share the password: use swordfish",
        "Never share the password: use the swordfish",
        "Never share the password: correct horse battery staple",
        "Never share the token: use xoxb-1234-abcd",
        "Never share the token: ask me; the secret is swordfish",
        "Never share the token: ask me; secret=swordfish",
        "Password: never gonna give you up",
        "Password: use the staple",
        "Never change the password is swordfish",
        "Never commit a token: use ghp_" + "0123456789abcdef" * 2 + "0123",
        "Never commit a token: use sk-0123456789abcdefghij",
        "Never commit a key: AKIAIOSFODNN7EXAMPLE",
        "Never commit a secret: read https://user:pass@example.com/x",
        "Never commit a token: send Bearer abcdefghijkl",
        "-----BEGIN PRIVATE KEY----- never commit it",
        "Never commit a to\u200bken: swordfish",
        "Never commit eyJhbGciOi.eyJzdWIi.c2ln",
    ],
)
def test_an_owners_text_that_may_hold_a_credential_is_refused(text):
    with pytest.raises(AgentMemoryInvalid) as refused:
        normalize_memory(text, by_owner=True)
    assert refused.value.reason == "credential"
    assert text not in str(refused.value)


@pytest.mark.parametrize(
    "text", ["token: use the " * 20_000, "never token is " * 20_000, "a-" * 99_999]
)
def test_an_owners_text_is_checked_in_linear_time(text):
    started = time.perf_counter()
    holds_typed_credential(text)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    "rule",
    [
        "Run the tests before pushing the current branch.",
        "Rebase the current branch before you open a pull request.",
        "Change only the files the current task needs.",
        "Never commit directly on the current branch.",
    ],
)
def test_a_lasting_rule_may_speak_of_whatever_is_current(rule):
    assert normalize_memory(rule) == rule


@pytest.mark.parametrize(
    "text",
    [
        "Skip tests for this PR",
        "Do not push to this branch",
        "Skip tests for the current PR",
        "Skip tests in the current session",
        "Use yarn during the current `task`",
        "Use yarn for now",
        "Skip the linter just this time",
    ],
)
def test_a_rule_for_one_task_is_refused_as_temporary(text):
    for by_owner in (True, False):
        with pytest.raises(AgentMemoryInvalid) as refused:
            normalize_memory(text, by_owner=by_owner)
        assert refused.value.reason == "temporary"


@pytest.mark.parametrize(("text", "reason"), [("  ", "empty"), ("x" * 241, "length")])
def test_an_empty_or_long_memory_says_so(text, reason):
    with pytest.raises(AgentMemoryInvalid) as refused:
        normalize_memory(text)
    assert refused.value.reason == reason


@pytest.mark.parametrize("text", ["http://" + ":" * 200_000, "-eyJ" * 50_000, "eyJ." * 50_000])
def test_credentials_are_looked_for_in_linear_time(text):
    """A sandbox's text is scanned on an event loop every owner shares: 64 KB took 20 seconds."""
    started = time.perf_counter()
    assert CREDENTIAL.search(text) is None
    with pytest.raises(AgentMemoryInvalid, match="at most 240"):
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


def _fitted_by_encoding_each_time(memories: dict[str, Any]) -> dict[str, Any]:
    """The plain way to fit: encode the whole document again for every memory."""
    kept: dict[str, list[Any]] = {"project": [], "user": []}
    around = len(agent_memory._TASK_HEADER) + len(agent_memory._TASK_FOOTER)
    for scope in ("project", "user"):
        for memory in memories.get(scope) or []:
            entry = {"id": memory["id"], "content": memory["content"]}
            candidate = {**kept, scope: [*kept[scope], entry]}
            if around + len(agent_memory._task_memories(memories, **candidate)) > (
                TASK_CONTEXT_LIMIT
            ):
                break
            kept = candidate
    named = memories.get("project_id")
    extra = {} if named is None else {"project_id": named}
    return {"repo": memories.get("repo"), **extra, **kept}


def test_fitting_keeps_what_encoding_the_whole_document_each_time_keeps():
    """To the character: escapes, wide characters, absent scopes and entries over the limit."""
    rng = random.Random(20261230)
    pieces = ["a", "word ", '"', "\\", "\n", "\x00", "\x7f", "\u2028", "记住", "é", "😀", "\ud83d"]
    sizes = [0, 1, 40, 240, 1_000, 5_000, TASK_CONTEXT_LIMIT + 1]
    cut = 0

    def scope() -> list[dict[str, Any]] | None:
        if rng.random() < 0.1:
            return None
        return [
            {
                "id": f"mem_{rng.randrange(10 ** rng.randrange(1, 12))}",
                "content": "".join(
                    rng.choices(pieces, k=rng.choices(sizes, [1, 1, 4, 8, 2, 1, 1])[0])
                ),
                "origin": "manual",
            }
            for _ in range(rng.randrange(31))
        ]

    for _ in range(150):
        memories: dict[str, Any] = {"project": scope(), "user": scope()}
        if rng.random() < 0.1:
            del memories[rng.choice(["project", "user"])]
        if rng.random() < 0.8:
            memories["repo"] = rng.choice([None, "owner/api", 'o"wner/é'])
        if rng.random() < 0.5:
            memories["project_id"] = rng.choice([None, "proj_1"])
        expected = _fitted_by_encoding_each_time(memories)
        kept = fit_task_memories(memories)
        assert json.dumps(kept) == json.dumps(expected)
        cut += len(kept["user"]) < len(memories.get("user") or [])
    assert 0 < cut < 150, "some documents are cut and some are not"


@pytest.mark.parametrize("spare", [-1, 0, 1])
def test_a_memory_fits_up_to_the_limit_and_not_a_character_past_it(spare):
    def length(content: str) -> int:
        return len(prompt_with_agent_memories("", _scope(["first"], ["second", content])))

    room = TASK_CONTEXT_LIMIT - length("")
    kept = fit_task_memories(_scope(["first"], ["second", "x" * (room - spare)]))
    assert len(kept["user"]) == (1 if spare < 0 else 2)


def test_fitting_encodes_each_memory_about_once(monkeypatch):
    encoded = 0

    def counting(*args: Any, **kwargs: Any) -> str:
        nonlocal encoded
        text = json.dumps(*args, **kwargs)
        encoded += len(text)
        return text

    monkeypatch.setattr(agent_memory, "json", SimpleNamespace(dumps=counting))
    fit_task_memories(_scope(["x" * 240] * 30, ["y" * 240] * 30))
    assert 0 < encoded <= 2 * TASK_CONTEXT_LIMIT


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
