"""Source-control names the wire models validate: repositories and git refs."""

from __future__ import annotations

# `owner/name`; no leading `-`, which git's argv would read as an option.
REPO_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"


_REF_FORBIDDEN_CHARS = frozenset(" ~^:?*[\\")


def is_ref_name(ref: str) -> bool:
    """Whether git would accept ``ref`` as the name of a branch or tag.

    The rules of ``git check-ref-format --allow-onelevel``, plus no leading ``-``. They also keep a
    user's ref a ref inside a GitHub API path: no ``..`` segment, no ``?``, no control character.
    """
    if not ref or ref == "@" or ref.startswith(("-", "/")) or ref.endswith(("/", ".")):
        return False
    if ".." in ref or "//" in ref or "@{" in ref:
        return False
    if any(char in _REF_FORBIDDEN_CHARS or ord(char) < 0x20 or ord(char) == 0x7F for char in ref):
        return False
    return not any(part.startswith(".") or part.endswith(".lock") for part in ref.split("/"))
