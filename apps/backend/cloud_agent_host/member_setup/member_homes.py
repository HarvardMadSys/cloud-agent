"""Where each member keeps its private provider home, and how a member claims it.

Codex, OpenCode and Kilo keep their provider state in a home private to the member's UID.
Each CLI's own member script and the Fork copy into a child's home start with one of these
prologues, so every start judges the home the same way.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox import CHAT_STATE_DIR
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox_files import PRIVATE_MEMBER_HOME_COLLECTIONS
from cloud_agent_host.driver_errors import DriverError
from cloud_agent_host.member_setup.member_preparation import MemberStep, run_member_steps
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.member_setup.member_preparation import MemberPreparation
    from cloud_agent_host.resident_transport import ResidentLaunch

# These CLIs perform owner-only chmod, SQLite or project-lock operations on their homes, so
# fork siblings, which run as distinct UIDs, cannot share one. The state captured at a fork
# is copied into the child's home before the two resume.
PRIVATE_MEMBER_STATE_ROOTS = dict(
    zip(("codex", "opencode", "kilo"), PRIVATE_MEMBER_HOME_COLLECTIONS, strict=True)
)

#: The owner and the name of a home, as they are listed.
_LISTED_HOME = re.compile(r"(?P<uid>[0-9]{1,9}) (?P<key>[0-9a-f]{64})")

#: Exit status of a member script that found its collection untrusted. The caller secures
#: the collections as the sandbox user and asks once more.
UNTRUSTED_COLLECTION_EXIT = 75

# Each home is private to its member UID: its config and plugins run at every start as that
# member, with that member's grant and MCP token. Mode 0700 keeps a sibling out; the sticky,
# sandbox-owned (``$trusted``) collection and root keep a sibling from renaming the home away
# and planting its own tree between this check and the CLI's start
# (SandboxFiles.ensure_private_member_collections). A home that is a symlink or belongs
# to another UID is refused. A sibling can still squat on an unused name, which only refuses
# that start. Shell prologue; expects ``$target`` and ``$trusted``.
_PRIVATE_MEMBER_HOME_CHECK = (
    "collection=${target%/*}; root=${collection%/*}; "
    'if test -z "$(find "$root" -maxdepth 0 -type d -uid "$trusted" -perm -1000)" '
    '|| test -z "$(find "$collection" -maxdepth 0 -type d -uid "$trusted" '
    '-perm -3770 ! -perm /0007)"; then '
    'echo "member provider collection is not trusted" >&2; '
    f"exit {UNTRUSTED_COLLECTION_EXIT}; fi; "
    "umask 0077; "
)
_PRIVATE_MEMBER_HOME_CLAIM = (
    'mkdir -p -- "$target"; '
    'if test -L "$target" || test ! -d "$target" '
    '|| test "$(stat -c %u -- "$target")" != "$(id -u)"; then '
    'echo "member provider home is not owned by this member" >&2; exit 1; fi; '
    'chmod u=rwx,go=,g-s -- "$target"; '
)
# Judged on every start. Every legitimate writer of a home runs as its member, so an entry
# owned by any other UID was put there by someone else, such as a sibling writing into a home
# its own member's processes had opened. Such a home is refused, and first renamed so the
# next start can begin clean: to an unpredictable name, since a sibling could take a guessable
# one in the sticky collection. A walk that cannot be completed is refused too.
_PRIVATE_MEMBER_HOME_VERIFY = (
    'foreign=$(find "$target" -xdev ! -uid "$(id -u)" -print -quit); '
    'if test -n "$foreign"; then '
    "attempt=0; "
    'until aside=$(mktemp -u -- "$target.refused-XXXXXXXXXXXXXXXX") '
    '&& mv -T -- "$target" "$aside" 2>/dev/null; do '
    'attempt=$((attempt + 1)); test "$attempt" -lt 3 || break; done; '
    'echo "member provider home holds another UID files" >&2; exit 1; fi; '
)
PRIVATE_MEMBER_HOME_PROLOGUE = (
    _PRIVATE_MEMBER_HOME_CHECK + _PRIVATE_MEMBER_HOME_CLAIM + _PRIVATE_MEMBER_HOME_VERIFY
)
#: For a home the script empties before it fills it: a fork child's.
NEW_PRIVATE_MEMBER_HOME_PROLOGUE = _PRIVATE_MEMBER_HOME_CHECK + _PRIVATE_MEMBER_HOME_CLAIM


def member_state_dir(launch: ResidentLaunch) -> str:
    """This member's private provider home, or the shared state root for a CLI without one."""
    root = PRIVATE_MEMBER_STATE_ROOTS.get(launch.runtime_id)
    if root is None:
        return CHAT_STATE_DIR
    return f"{root}/{member_key(launch.thread_id)}"


def member_key(thread_id: str) -> str:
    """The name of the chat's private provider home in its collection."""
    return hashlib.sha256(thread_id.encode("utf-8")).hexdigest()


def remove_member_homes(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    unwanted: Callable[[str], bool],
    *,
    timeout_s: float,
) -> None:
    """Remove the private provider homes whose :func:`member_key` is ``unwanted``.

    Only its own UID can open a home, so each owner removes its own.
    """
    collection = PRIVATE_MEMBER_STATE_ROOTS.get(spec.runtime_id)
    if collection is None:
        return
    listed = manager.exec_capture(
        spec,
        [
            "/bin/sh", "-c",
            'test ! -d "$1" || exec find "$1" -mindepth 1 -maxdepth 1 -type d -printf "%U %f\\n"',
            "sh", collection,
        ],
        workdir="/",
        timeout_s=timeout_s,
    )  # fmt: skip
    if listed.returncode != 0:
        raise SandboxError("private member homes could not be listed")
    owned: dict[int, list[str]] = defaultdict(list)
    for line in listed.stdout.decode("ascii", "replace").splitlines():
        home = _LISTED_HOME.fullmatch(line)
        if home is not None and unwanted(home["key"]):
            owned[int(home["uid"])].append(f"{collection}/{home['key']}")
    members = range(MEMBER_UID_BASE, MEMBER_UID_BASE + spec.resident_slot_capacity)
    for uid in sorted(owned.keys() & members):
        removed = manager.exec_capture(
            spec,
            ["rm", "-rf", "--", *owned[uid]],
            workdir="/",
            timeout_s=timeout_s,
            user_uid=uid,
            user_gid=manager.backend.gid,
        )
        if removed.returncode != 0:
            raise SandboxError(
                "a private member home could not be removed: "
                + removed.stderr.decode("utf-8", "replace")[-300:]
            )


#: Closes the image-created home, open to the group as ``useradd`` leaves it, and gives the CLI a
#: temporary directory inside it.
_CLOSE_MEMBER_HOME = (
    'home="$1"; temporary="$2"; '
    'if test -L "$home" || test ! -d "$home" || test ! -O "$home"; then '
    'echo "member home is not this member\'s" >&2; exit 1; fi; '
    'chmod 0700 -- "$home" || exit 1; '
    'if test -L "$temporary" || test ! -d "$temporary"; then '
    'rm -f -- "$temporary" && mkdir -- "$temporary" || exit 1; fi; '
    'chmod 0700 -- "$temporary"'
)


def member_home(slot_id: int) -> str:
    """The ``HOME`` of one member slot's CLI."""
    return f"/home/agent-member-{slot_id}"


def member_tmpdir(slot_id: int) -> str:
    """One member slot's own temporary directory.

    ``/tmp`` is every member's. The CLIs keep command output there and native libraries that they
    load, some under a name another member's CLI also uses.
    """
    return f"{member_home(slot_id)}/.tmp"


def close_member_home_step(slot_id: int) -> MemberStep:
    """Close the slot's home to every other UID, as a CLI that creates group-open files needs."""
    return MemberStep(
        (
            *("/bin/sh", "-c", _CLOSE_MEMBER_HOME, "sh"),
            member_home(slot_id),
            member_tmpdir(slot_id),
        ),
        timeout_s=30,
        failure=lambda stderr: DriverError(
            "member home could not be closed: " + stderr.decode("utf-8", "replace")[-300:]
        ),
    )


#: Set aside in one directory per root, by a name that nothing in the place could have foreseen.
_SET_ASIDE = ".earlier-chat-"
#: Within the limit of its step, so that the program is over once the step is, whoever ran it.
_EMPTYING_S = 50

#: Common to the two programs below. Neither starts a process: one that outlived the program would
#: go on removing files of the chat that has the place by then.
_EMPTYING = f"""\
import errno, os, secrets, shutil, signal, stat, sys
signal.alarm({_EMPTYING_S})
os.umask(0o077)
uid = os.getuid()
def directory(path):
    return stat.S_ISDIR(os.lstat(path).st_mode)
def mine(path):
    try:
        return os.lstat(path).st_uid == uid
    except FileNotFoundError:
        # Another member's own, removed meanwhile.
        return False
def remove(path):
    shutil.rmtree(path, ignore_errors=True)
    if not os.path.lexists(path):
        return
    # A directory its owner may not write to, as in Go's module cache.
    os.chmod(path, 0o700)
    for folder, names, _ in os.walk(path):
        for name in names:
            inner = os.path.join(folder, name)
            if directory(inner) and mine(inner):
                os.chmod(inner, 0o700)
    shutil.rmtree(path)
"""

#: Renames never follow a link, and take no time however much is there. A directory that an image
#: layer holds, as after a checkpoint, cannot be renamed on overlayfs: it is removed at once.
_SET_PLACE_ASIDE = (
    _EMPTYING
    + f"""\
def set_aside(root, names):
    if not names:
        return
    aside = os.path.join(root, {_SET_ASIDE!r} + secrets.token_hex(16))
    os.mkdir(aside)
    for number, name in enumerate(names):
        path = os.path.join(root, name)
        if directory(path) and not mine(path):
            # Another user's directory can be renamed only where it is.
            os.rename(path, f"{{aside}}-{{number}}")
            continue
        if directory(path):
            os.chmod(path, 0o700)
        try:
            os.rename(path, os.path.join(aside, str(number)))
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            remove(path)
home, *collections = sys.argv[1:]
if not os.path.lexists(home):
    # The image makes every home: without one, no chat had the place.
    sys.exit()
if not directory(home) or not mine(home):
    raise RuntimeError('member home is not private')
os.chmod(home, 0o700)
set_aside(home, os.listdir(home))
if os.path.isdir('/etc/skel'):
    shutil.copytree('/etc/skel', home, symlinks=True, dirs_exist_ok=True)
    os.chmod(home, 0o700)
for root in collections:
    if os.path.lexists(root) and directory(root):
        set_aside(root, [name for name in os.listdir(root) if mine(os.path.join(root, name))])
"""
)
_REMOVE_SET_ASIDE = (
    _EMPTYING
    + f"""\
for root in sys.argv[1:]:
    if not os.path.lexists(root) or not directory(root):
        continue
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if name.startswith({_SET_ASIDE!r}) and directory(path) and mine(path):
            remove(path)
"""
)


def empty_place_steps(slot_id: int) -> tuple[MemberStep, MemberStep]:
    """Take what the chat that had a member slot before left in the homes private to its UID.

    Only a chat that was deleted, or a Fork that failed, gives its slot back. Its settings, such
    as a ``.gitconfig``, would apply to the next chat, whose CLI has the same UID and ``HOME``.
    The first step sets everything aside and restores the home the image made, and the place is
    not given to a chat without it. The second removes what was set aside. What it has no time
    for is used by nothing, and goes the next time the place is emptied, or with the sandbox.
    """
    # The earlier chat may have run another CLI.
    roots = (member_home(slot_id), *PRIVATE_MEMBER_HOME_COLLECTIONS)

    def failed(stderr: bytes) -> DriverError:
        return DriverError(
            "member home could not be emptied: " + stderr.decode("utf-8", "replace")[-300:]
        )

    limit = _EMPTYING_S + 10
    return (
        MemberStep(("python3", "-I", "-c", _SET_PLACE_ASIDE, *roots), limit, failed),
        MemberStep(
            ("python3", "-I", "-c", _REMOVE_SET_ASIDE, *roots),
            limit,
            failed,
            soft="files of an earlier chat not removed",
        ),
    )


# The member's own home is image-created and must be its UID's alone. The CLI's homes beneath
# it are created private, and one that is not the member's own (a link, another owner) is
# refused rather than used.
_PREPARE_CLI_HOME = """\
import os, pathlib, stat, sys
home = pathlib.Path(sys.argv[1])
uid = os.getuid()
member = home.parent.parent
info = member.lstat()
if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
    raise RuntimeError('member home is not private')
member.chmod(0o700)
os.umask(0o077)
for path in (home.parent, home):
    path.mkdir(exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
        raise RuntimeError('agent home is not member-owned')
    path.chmod(0o700)
"""


def prepare_member_cli_home(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    launch: ResidentLaunch,
    *,
    home: str,
    what: str,
    batch: MemberPreparation | None = None,
    script: str = "",
    args: tuple[str, ...] = (),
) -> None:
    """Create a CLI's private ``home`` for one chat as its member, queued on ``batch`` if given.

    ``script`` continues the preparation, with ``home`` and ``uid`` set and ``args`` from
    ``sys.argv[2]`` on.
    """
    step = MemberStep(
        ("python3", "-I", "-c", _PREPARE_CLI_HOME + script, home, *args),
        timeout_s=30,
        failure=lambda stderr: DriverError(
            f"{what} could not be prepared: " + stderr.decode("utf-8", "replace")[-300:]
        ),
    )
    run_member_steps(
        manager,
        spec,
        step,
        user_uid=MEMBER_UID_BASE + launch.slot_id,
        user_gid=manager.backend.gid,
        batch=batch,
    )
