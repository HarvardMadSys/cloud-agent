"""What the platform wraps an owner's prompt in: how much was added, and where it ends."""

from __future__ import annotations

from types import SimpleNamespace

from cloud_agent.application.turns.prompt_injections import claim_prompt
from cloud_agent.application.workspace.sandbox_incidents import SandboxNotes
from cloud_agent_host.claimed_job import ClaimedJob


def test_claim_records_what_each_wrapper_added_and_never_its_text():
    prompt, injections = claim_prompt(
        "修复登录 bug",
        attachments=[{"path": ".attachments/spec.md", "name": "spec.md", "size": 10}],
        memories=None,
        skills=[{"name": "reviewer", "description": "Review code", "path": "skills/reviewer"}],
        ssh_servers=[],
        goal=None,
        plugins=[{"plugin": "acme/lint"}],
    )
    producers = [item["producer"] for item in injections]
    assert producers == ["attachments", "skills", "plugins"]
    # Every wrapper's characters add up to exactly what the prompt grew by.
    sized = [item for item in injections if item["chars"] is not None]
    assert sum(item["chars"] for item in sized) == len(prompt) - len("修复登录 bug")
    for item in sized:
        assert item["ascii"] + item["cjk"] <= item["chars"]
    assert injections[1]["names"] == ["reviewer"]
    assert injections[2] == {
        "producer": "plugins",
        "items": 1,
        "names": ["acme/lint"],
        "chars": None,
    }
    # Sizes and names only: no injected text travels in the record.
    assert all("text" not in item for item in injections)


def test_the_runner_knows_where_the_owners_words_begin():
    prompt, injections = claim_prompt(
        "修复登录 bug",
        attachments=[{"path": ".attachments/spec.md", "name": "spec.md", "size": 10}],
        memories=None,
        skills=[{"name": "reviewer", "description": "Review code", "path": "skills/reviewer"}],
        ssh_servers=[],
        goal={"state": "active", "objective": "ship", "rounds_used": 0, "max_rounds": None},
        plugins=[{"plugin": "acme/lint"}],
        sandbox=SandboxNotes(browser=True),
    )
    job = SimpleNamespace(context_injections=tuple(injections))
    notes, files = ClaimedJob.prompt_lead.fget(job)

    assert prompt[:notes].endswith("User task:\n")
    assert prompt[notes:].startswith("The user attached these files")
    assert prompt[notes + files :] == "修复登录 bug"


def test_a_claim_without_platform_context_records_nothing():
    prompt, injections = claim_prompt(
        "hello",
        attachments=None,
        memories=None,
        skills=None,
        ssh_servers=[],
        goal=None,
    )
    assert prompt == "hello"
    assert injections == []
