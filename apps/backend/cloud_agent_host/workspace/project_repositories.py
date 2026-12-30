"""Questions about all the repositories of a project, each asked in one command of its sandbox.

The commands run in the folder that holds the repositories. A repository is a folder of the agent's
there, so it can be gone, or no repository any more; that is an answer, and fails no command.
"""

from __future__ import annotations

import shlex
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

# A folder whose ``.git`` is gone is not to be taken for part of a repository around it.
_IN_EACH = 'export GIT_CEILING_DIRECTORIES="$PWD"; '


# Whether a folder's repository lacks a commit that an import could give it.
_LACKS = """
lacks() (
  cd "./$1" 2>/dev/null || exit 0
  git cat-file -e "$2^{commit}" 2>/dev/null; status=$?
  case "$status" in 0) exit 0 ;; 128) ;; *) exit "$status" ;; esac
  objects=$(git rev-parse --git-path objects 2>/dev/null); status=$?
  case "$status" in
    0) [ -w "$objects" ] || exit 0 ;;
    128)
      # An import makes a repository where there is none, and touches none Git cannot open.
      if [ -e .git ]; then names=$(ls -A .git 2>/dev/null) && [ -z "$names" ] || exit 0; fi
      [ -w . ] || exit 0 ;;
    *) exit "$status" ;;
  esac
  printf "%s\\n" "$1"
)
"""


def missing_commits_script(commits: Iterable[tuple[str, str]]) -> str:
    """Name each folder, of ``(folder, commit)``, whose repository is to be given that commit.

    One that is gone, or that Git cannot open, is not named: no import helps there, and the chat
    goes on without it. Git exits with 128 for a commit it cannot find and for a repository it
    cannot open; any other failure, such as a command that was killed, is no answer, and fails the
    command.
    """
    pairs = shlex.join(part for pair in commits for part in pair)
    return (
        f"{_IN_EACH}{_LACKS}set -- {pairs}; "
        'while [ "$#" -gt 1 ]; do lacks "$1" "$2" || exit "$?"; shift 2; done'
    )


def starting_commits_script(folders: Sequence[str]) -> str:
    """Name the commit that each repository in ``folders`` was checked out at, after its folder.

    The oldest entry of HEAD's log is the checkout, whatever the agent committed since. Without a
    log, HEAD is the best there is.
    """
    return (
        f"{_IN_EACH}for folder in {shlex.join(folders)}; do "
        '[ -d "$folder" ] || continue; '
        'commit=$(git -C "$folder" rev-list --walk-reflogs HEAD 2>/dev/null | tail -n 1); '
        '[ -n "$commit" ] || '
        'commit=$(git -C "$folder" rev-parse --verify --quiet "HEAD^{commit}" 2>/dev/null) || '
        'continue; printf "%s %s\\n" "$folder" "$commit"; done'
    )


def starting_commits(output: str) -> dict[str, str]:
    """The commit of each folder that :func:`starting_commits_script` printed."""
    return dict(line.split(" ", 1) for line in output.splitlines())


def finished_script(folders: Sequence[str]) -> str:
    """Say of each of ``folders`` whether the last step of preparing a workspace has reached it.

    That step makes every repository one its group shares, once all files are there and open to the
    group (``sandbox_files.SHARED_WORKSPACE_PERMISSIONS_SCRIPT``). A clone or an archive of one
    never says so, and such a folder is not named. Git exits with 1 for a setting that is not there
    and for a file it may not open, and with 128 for a file it cannot parse. Any other failure is
    no answer.
    """
    return (
        f"for folder in {shlex.join(folders)}; do "
        '[ -d "$folder" ] || continue; config=$folder/.git/config; '
        'if [ -x "$folder" ] && { [ ! -d "$folder/.git" ] || [ -x "$folder/.git" ]; }; then '
        '[ -e "$config" ] || continue; '
        'if [ -r "$config" ]; then '
        'shared=$(git config --file "$config" --get core.sharedRepository); status=$?; '
        "else status=128; fi; else status=128; fi; "
        'case "$status" in '
        '0) [ "$shared" != group ] || printf "finished %s\\n" "$folder" ;; '
        '1) ;; 128) printf "unreadable %s\\n" "$folder" ;; *) exit "$status" ;; esac; done'
    )


def finished_folders(output: str) -> tuple[list[str], list[str]]:
    """The folders :func:`finished_script` found finished, and those whose settings it could not read."""
    said = [line.split(" ", 1) for line in output.splitlines()]
    return (
        [folder for state, folder in said if state == "finished"],
        [folder for state, folder in said if state == "unreadable"],
    )
