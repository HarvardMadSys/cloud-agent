"""What the platform tells an agent about the sandbox it works in.

Only facts the agent cannot discover itself; how the work is done is the user's and the
repository's to say.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.github_relay_env import relay_configured

if TYPE_CHECKING:
    from cloud_agent_host.resident_transport import ResidentLaunch

#: The REST equivalents of ``gh`` subcommands that use GraphQL, which the relay refuses.
_REST = """\
- Open a pull request: `gh api repos/{repo}/pulls -f title=... -f head=<branch> -f base=<base> -f body=...` (add `-F draft=true` for a draft)
- Read a pull request: `gh api repos/{repo}/pulls/<number>`
- Its checks: `gh api repos/{repo}/commits/<sha>/check-runs`, and `gh api repos/{repo}/commits/<sha>/status`
- Its reviews and comments: `gh api repos/{repo}/pulls/<number>/reviews`, `gh api repos/{repo}/pulls/<number>/comments`
- Merge it: `gh api -X PUT repos/{repo}/pulls/<number>/merge -f sha=<head sha>`"""


_LOCAL_HISTORY = (
    "The checkout is shallow: it contains the pinned commit and its parent. "
    "When this conversation named a base branch, that name is a local branch "
    "pointing at the pinned commit. `git branch` lists it; it is not always "
    "`main`. Diff against that local branch, or with `git show HEAD`."
)


#: A project names no branch: each repository starts at its default branch, which has no local branch.
_PROJECT_HISTORY = (
    "Each checkout is shallow: it contains one commit, the newest of the repository's default "
    "branch when this conversation started, and its parent. There is no local branch with the "
    "default branch's name."
)


#: The same in every chat, whatever its repository. The agent's umask is 0002, so that the owner's
#: terminal, MCP servers and Forks can use what it makes in the workspace.
_FILE_MODES = (
    "Other processes of this sandbox, such as this user's other chats in it, can read the files you "
    "create in `/tmp`: put temporary files that hold secrets in `$TMPDIR`. New files are also "
    "group-writable, which OpenSSH refuses: run `chmod 600` on those in `~/.ssh` and `~/.gnupg`."
)


def _coauthor_lines(launch: ResidentLaunch, *, coauthor_trailer: bool) -> list[str]:
    if not launch.git_coauthor or not coauthor_trailer:
        return []
    return [
        "End every commit message with this trailer, after a blank line:",
        f"`Co-Authored-By: {launch.git_coauthor}`",
    ]


def _instructions_without_relay(launch: ResidentLaunch, *, coauthor_trailer: bool) -> str:
    """What to say when this host does not send GitHub through the relay.

    The placeholder credential is then rejected, but the parent and base branch are local.
    """
    repo = launch.github_repo
    lines = [
        "# Working in this Cloud Agent sandbox",
        "",
        f"This workspace is a checkout of `{repo}`; `origin` is `https://github.com/{repo}.git`.",
        "",
        _LOCAL_HISTORY,
        "",
        "GitHub credentials are not available in this environment. `git fetch`, "
        "`git push`, and `gh` cannot authenticate. Do not fetch the base to "
        "compare; review and edit the local checkout.",
        "",
        _FILE_MODES,
        "",
        "Your commits are authored by the user who owns this conversation "
        "(GIT_AUTHOR_* is set); do not change the author.",
        *_coauthor_lines(launch, coauthor_trailer=coauthor_trailer),
    ]
    return "\n".join(lines) + "\n"


def _multi_repo_instructions(launch: ResidentLaunch, *, coauthor_trailer: bool) -> str:
    mount_lines = [
        f"- `/workspace/{mount}/` -> `{repo}` (`origin` is `https://github.com/{repo}.git`)"
        for mount, repo in launch.github_repositories
    ]
    relay_section = (
        [
            "`git push`, `git fetch` and `gh api` act on GitHub as the user who owns "
            "this conversation across all repositories listed above. Other repositories "
            "are reachable read-only and anonymously.",
            "",
            f"{_PROJECT_HISTORY} `gh api repos/{{owner}}/{{repo}} --jq .default_branch` prints "
            "that name, which is the base of a pull request. Fetching is for history beyond the "
            "parent.",
        ]
        if relay_configured()
        else [
            _PROJECT_HISTORY,
            "",
            "GitHub credentials are not available in this environment. `git fetch`, "
            "`git push`, and `gh` cannot authenticate.",
        ]
    )
    rest_section = (
        [
            "",
            "`gh` subcommands that use GraphQL (`gh pr create`, `gh pr view`, "
            "`gh pr checks`, `gh pr merge`) do not work here. Use the REST API, replacing "
            "`{owner}/{repo}` with the target repository above:",
            _REST.format(repo="{owner}/{repo}"),
            "",
            "Deleting branches and pushing tags are refused, as is a repository's "
            "administration (settings, webhooks, secrets, branch protection).",
        ]
        if relay_configured()
        else []
    )
    lines = [
        "# Working in this Cloud Agent sandbox",
        "",
        "This workspace holds multiple Git repositories under `/workspace`:",
        *mount_lines,
        "",
        *relay_section,
        "",
        _FILE_MODES,
        "",
        "Your commits are authored by the user who owns this conversation "
        "(GIT_AUTHOR_* is set); do not change the author.",
        *_coauthor_lines(launch, coauthor_trailer=coauthor_trailer),
        *rest_section,
    ]
    return "\n".join(lines) + "\n"


def platform_instructions(launch: ResidentLaunch, *, coauthor_trailer: bool) -> str:
    """The instructions for one member. Without a repository to act on, they are about files alone.

    ``coauthor_trailer`` is false for a CLI that adds the trailer itself.
    """
    if (
        launch.github_credential
        and getattr(launch, "github_repositories", None)
        and not launch.github_repo
    ):
        return _multi_repo_instructions(launch, coauthor_trailer=coauthor_trailer)
    if not launch.github_credential or not launch.github_repo:
        return f"# Working in this Cloud Agent sandbox\n\n{_FILE_MODES}\n"
    if not relay_configured():
        return _instructions_without_relay(launch, coauthor_trailer=coauthor_trailer)
    repo = launch.github_repo
    lines = [
        "# Working in this Cloud Agent sandbox",
        "",
        f"This workspace is a checkout of `{repo}`; `origin` is "
        f"`https://github.com/{repo}.git` (add it with `git remote add origin` if it "
        "is missing). `git push`, `git fetch` and `gh api` act on GitHub as the "
        "user who owns this conversation, for this repository only. Other "
        "repositories are reachable read-only and anonymously.",
        "",
        f"{_LOCAL_HISTORY} Fetching is for history beyond the parent.",
        "",
        _FILE_MODES,
        "",
        "Your commits are authored by that user already (GIT_AUTHOR_* is set); do "
        "not change the author.",
        *_coauthor_lines(launch, coauthor_trailer=coauthor_trailer),
        "",
        "`gh` subcommands that use GraphQL (`gh pr create`, `gh pr view`, "
        "`gh pr checks`, `gh pr merge`) do not work here. Use the REST API:",
        _REST.format(repo=repo),
        "",
        "Deleting branches and pushing tags are refused, as is a repository's "
        "administration (settings, webhooks, secrets, branch protection).",
    ]
    return "\n".join(lines) + "\n"
