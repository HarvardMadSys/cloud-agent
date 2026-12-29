"""Named multi-repository project rules: safe mount paths and disambiguation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from cloud_agent.domain.errors import Refused
from cloud_agent.domain.source_control import REPO_PATTERN

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Any

PROJECT_ID_PATTERN = r"^aproj_[0-9a-f]{16}$"
MAX_PROJECT_REPOSITORIES = 10
MAX_PROJECT_NAME_LENGTH = 80
#: What becomes of a deleted project's conversations.
ProjectConversationsAction = Literal["keep", "archive", "delete"]
MOUNT_PATH_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,139}$"

_REPO_RE = re.compile(REPO_PATTERN)
_MOUNT_RE = re.compile(MOUNT_PATH_PATTERN)
_UNSAFE_LEADING_RE = re.compile(r"^[^A-Za-z0-9]+")


class ProjectNotFound(Refused):
    """No active named project with this id belongs to the caller."""

    def __init__(self, message: str = "Project not found.") -> None:
        super().__init__("not_found", "project_not_found", message)


class ProjectNameTaken(Refused):
    """The caller already has an active named project with this name."""

    def __init__(self, message: str) -> None:
        super().__init__("conflict", "project_name_taken", message)


class ProjectConflict(Refused):
    """The project's revision moved since the caller read it."""

    def __init__(self, message: str, *, current_revision: int | None = None) -> None:
        super().__init__("conflict", "project_conflict", message)
        self.current_revision = current_revision


class ProjectInvalid(Refused):
    """A project's name, repository list or mount alias violates domain bounds."""

    def __init__(self, message: str) -> None:
        super().__init__("invalid", "invalid_project", message)


@dataclass(frozen=True, slots=True)
class ResolvedProjectRepository:
    """One validated repository entry in a named project, ready for persistence."""

    repo: str
    mount_path: str
    ordinal: int


def conversation_repositories(turn: Mapping[str, Any]) -> list[str]:
    """The repositories a turn's conversation works in: its own, its project's, or none."""
    if turn["repo"] is not None:
        return [str(turn["repo"])]
    return [str(entry["repo"]) for entry in turn.get("thread_repositories") or []]


def trimmed_project_name(name: str) -> str:
    """The name without the space around it, or raise :class:`ProjectInvalid`."""
    trimmed = name.strip()
    if not 1 <= len(trimmed) <= MAX_PROJECT_NAME_LENGTH:
        raise ProjectInvalid(
            f"Project name must be between 1 and {MAX_PROJECT_NAME_LENGTH} characters."
        )
    return trimmed


def _safe_default_segment(raw: str) -> str:
    cleaned = _UNSAFE_LEADING_RE.sub("", raw)
    if not cleaned:
        cleaned = f"repo_{raw.lstrip('.-_')}"
    return cleaned[:140]


def validate_mount_path(mount_path: str) -> str:
    """Validate a single subdirectory segment under ``/workspace``."""
    candidate = mount_path.strip()
    if (
        not _MOUNT_RE.fullmatch(candidate)
        or candidate in {".", ".."}
        or candidate.lower() == ".git"
    ):
        raise ProjectInvalid(
            f"Directory alias {mount_path!r} must start with a letter or digit and contain only "
            "letters, digits, '.', '_' or '-'."
        )
    return candidate


def resolve_project_repositories(
    entries: Sequence[tuple[str, str | None]],
) -> list[ResolvedProjectRepository]:
    """Validate ``(repo, mount_path)`` pairs and auto-disambiguate colliding basenames."""
    if not 1 <= len(entries) <= MAX_PROJECT_REPOSITORIES:
        raise ProjectInvalid(
            f"A project must include between 1 and {MAX_PROJECT_REPOSITORIES} repositories."
        )
    seen_repos: set[str] = set()
    parsed: list[tuple[str, str, str, str | None]] = []
    default_counts: dict[str, int] = {}
    for repo_raw, alias_raw in entries:
        repo = repo_raw.strip()
        if not _REPO_RE.fullmatch(repo):
            raise ProjectInvalid(f"Invalid repository name {repo_raw!r}.")
        folded_repo = repo.casefold()
        if folded_repo in seen_repos:
            raise ProjectInvalid(f"Repository {repo!r} is listed more than once.")
        seen_repos.add(folded_repo)
        owner, name = repo.split("/", 1)
        explicit = alias_raw.strip() if alias_raw and alias_raw.strip() else None
        if explicit is None:
            default_key = _safe_default_segment(name).casefold()
            default_counts[default_key] = default_counts.get(default_key, 0) + 1
        parsed.append((repo, owner, name, explicit))

    seen_mounts: set[str] = set()
    resolved: list[ResolvedProjectRepository] = []
    for ordinal, (repo, owner, name, explicit) in enumerate(parsed):
        if explicit is not None:
            mount_path = validate_mount_path(explicit)
        else:
            short = _safe_default_segment(name)
            raw_mount = (
                f"{_safe_default_segment(owner)}__{name}"
                if default_counts.get(short.casefold(), 0) > 1
                else short
            )
            mount_path = validate_mount_path(raw_mount[:140])
        folded_mount = mount_path.casefold()
        if folded_mount in seen_mounts:
            raise ProjectInvalid(
                f"Directory alias {mount_path!r} collides with another repository in this project."
            )
        seen_mounts.add(folded_mount)
        resolved.append(
            ResolvedProjectRepository(repo=repo, mount_path=mount_path, ordinal=ordinal)
        )
    return resolved
