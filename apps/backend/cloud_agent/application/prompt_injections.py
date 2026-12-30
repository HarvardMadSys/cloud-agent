"""What the platform adds to a turn's prompt at claim, and how much of it.

Each wrapper only adds text around the prompt, so what it added is the difference it
made: recorded per wrapper as counts and names, never the text. The runner stores
the record on the attempt's ``started`` event.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.goals.prompts import prompt_with_goal
from cloud_agent.application.integrations.ssh_servers import prompt_with_ssh_servers
from cloud_agent.application.workspace.sandbox_incidents import BROWSER_NOTE, SandboxNotes
from cloud_agent.attachments.selection import prompt_with_attachments
from cloud_agent.memory.agent_memory import fit_task_memories, prompt_with_agent_memories
from cloud_agent.skills.selection import prompt_with_skills
from cloud_agent_shared.git.branches import branch_name_for
from cloud_agent_shared.text_tokens import split_counts

if TYPE_CHECKING:
    from collections.abc import Callable

#: Names one injection record lists (skills, plugins).
MAX_NAMES = 20


def _names(rows: list[dict[str, Any]] | None, key: str) -> list[str]:
    return [str(row.get(key))[:120] for row in rows or [] if row.get(key)][:MAX_NAMES]


def prompt_with_workspace_manifest(
    prompt: str,
    *,
    project_name: str | None,
    repositories: list[dict[str, Any]] | None,
    branch_thread_id: str | None,
) -> str:
    """Describe the ``/workspace/<mount_path>`` multi-repository layout of a Named Project.

    Every checkout is on the branch of the chat that made the workspace, ``branch_thread_id``.
    """
    if not repositories:
        return prompt
    branch = branch_name_for(branch_thread_id) if branch_thread_id else "agent/<thread>"
    header = f"Project: {project_name}" if project_name else "Multi-repository project workspace"
    repo_lines = [
        f"- `/workspace/{entry['mount_path']}/` -> `{entry['repo']}` (branch `{branch}`)"
        for entry in repositories
    ]
    manifest = "\n".join(
        [
            "<workspace_manifest>",
            header,
            "Your working directory `/workspace` is a container directory holding these Git repositories (it is not itself a Git repository):",
            *repo_lines,
            "When working inside a repository, read its `/workspace/<dir>/AGENTS.md` or `/workspace/<dir>/CLAUDE.md` if present, and run `git` commands, commits, pushes, and pull requests per repository directory.",
            "</workspace_manifest>",
            "",
            "",
        ]
    )
    return manifest + prompt


def claim_prompt(
    task_prompt: str,
    *,
    attachments: list[dict[str, Any]] | None,
    memories: dict[str, Any] | None,
    skills: list[dict[str, Any]] | None,
    ssh_servers: list[dict[str, Any]],
    goal: dict[str, Any] | None,
    plugins: list[dict[str, Any]] | None = None,
    sandbox: SandboxNotes | None = None,
    project_name: str | None = None,
    repositories: list[dict[str, Any]] | None = None,
    branch_thread_id: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """The prompt the turn runs with, and what each platform wrapper added to it."""
    kept = fit_task_memories(memories) if memories is not None else None
    notes = sandbox or SandboxNotes()
    steps: list[tuple[str, Callable[[str], str], int, list[str]]] = [
        (
            "attachments",
            lambda prompt: prompt_with_attachments(prompt, attachments),
            len(attachments or []),
            [],
        ),
        (
            "workspace_manifest",
            lambda prompt: prompt_with_workspace_manifest(
                prompt,
                project_name=project_name,
                repositories=repositories,
                branch_thread_id=branch_thread_id,
            ),
            len(repositories or []),
            _names(repositories, "repo"),
        ),
        (
            "memory",
            lambda prompt: prompt_with_agent_memories(prompt, memories),
            len((kept or {}).get("project") or []) + len((kept or {}).get("user") or []),
            [],
        ),
        (
            "skills",
            lambda prompt: prompt_with_skills(prompt, skills),
            len(skills or []),
            _names(skills, "name"),
        ),
        (
            "ssh_servers",
            lambda prompt: prompt_with_ssh_servers(prompt, ssh_servers),
            len(ssh_servers),
            [],
        ),
        (
            "sandbox_browser",
            lambda prompt: (BROWSER_NOTE + prompt) if notes.browser else prompt,
            1,
            [],
        ),
        (
            "sandbox_incidents",
            lambda prompt: notes.incidents_text() + prompt,
            notes.untold,
            [],
        ),
        ("goal", lambda prompt: prompt_with_goal(prompt, goal), 1, []),
    ]
    prompt = task_prompt
    counts = split_counts(prompt)
    injections: list[dict[str, Any]] = []
    for producer, wrap, items, names in steps:
        wrapped = wrap(prompt)
        added = len(wrapped) - len(prompt)
        if added > 0:
            after = split_counts(wrapped)
            injections.append(
                {
                    "producer": producer,
                    "items": items,
                    "chars": added,
                    "ascii": after[0] - counts[0],
                    "cjk": after[1] - counts[1],
                    **({"names": names} if names else {}),
                }
            )
            counts = after
        prompt = wrapped
    plugin_names = _names(plugins, "plugin")
    if plugins:
        injections.append(
            {"producer": "plugins", "items": len(plugins), "names": plugin_names, "chars": None}
        )
    return prompt, injections
