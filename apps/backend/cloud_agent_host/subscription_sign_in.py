"""A member on its owner's own vendor sign-in: where the login is kept, and the check.

The owner signs in with the agent's own CLI (``claude auth login``, ``codex
login --device-auth``, ``grok login --device-auth``, ``muse login``, ``agy acp
--login``) in a terminal that runs as the chat's member, with the same private
home the member's CLI keeps its state in, so the CLI finds the login where it
looks for it. The login itself is kept on the member's own tmpfs
(:func:`member_login_dir`), never in that home: the home is on the sandbox's
disk, which checkpoints, archives and deletion backups copy out of the
sandbox. Every check and every sign-in first puts the login's
place in order (:data:`_LOGIN_PLACE`), as the member, then runs the CLI's own
command.

Nothing here reads the login: the check asks the CLI's own status command,
and only its exit status is used. A CLI with no status command that keeps its
login in one file (Grok Build) has only that file's presence checked, never
what it holds. Where a deployment keeps an owner's sign-in
across their chats, ``cloud_agent_host.kept_logins`` copies the one login file
in and out; a sign-in here removes the chat's marker once it succeeds.

See ``cloud_agent_shared.subscriptions`` for the vocabulary and "Subscription
sign-in" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_WORKDIR,
    MEMBER_TMPFS_ROOT,
    antigravity_member_home,
    claude_member_config_dir,
    grok_member_home,
    muse_member_home,
)
from cloud_agent_host.container.sandbox import SANDBOX_PATH, SandboxSpec, runtime_bin_dir
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.member_setup.member_homes import PRIVATE_MEMBER_STATE_ROOTS
from cloud_agent_shared.host_settings import MAX_RESIDENT_SLOTS
from cloud_agent_shared.kept_logins import KEPT_LOGIN_MARKER, KEPT_LOGIN_NEW
from cloud_agent_shared.subscriptions import (
    SIGN_IN_REQUIRED,
    SubscriptionVendor,
    subscription_vendor,
)

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.manager_api.models import TerminalSignIn

#: How long the CLI's status command may take. It reads a local file; a CLI
#: that may refresh an expired login first is given time for that.
STATUS_TIMEOUT_S = 60.0
#: What the check and the sign-in terminal pass on from the member's launch
#: environment: where the CLI is, whose home it is, and where it keeps state.
_PASSED_ON = ("HOME", "PATH", "LANG", "LC_ALL", "TERM")
#: The check's exit status when a CLI with no status command has no login file
#: at all: nobody has signed in, so its CLI is not started only to say so.
_NO_LOGIN_FILE = 79

# Run as the member before the CLI's own status or login command, with the
# member's login dir, its provider home, whether the login files are links
# (1) or must be absent from the home (0), the login file names, ``--``, the
# session dirs, ``--``, and the command. A home that is not there yet belongs
# to a member that has never started here, so there is nothing to sign in to.
# The login dir's siblings are the logins of chats this slot held before; only
# this chat's is kept (removing one never follows its links into a home). A
# login file in the home is on the sandbox's disk: it is replaced by a link
# into the login dir, or removed where the CLI keeps its login in the dir
# itself, and so are the leftovers of a write the CLI did not finish. Each
# session dir, a path in the login dir, is made a link to the same path in the
# home, created if it is not there: the sessions the CLI keeps in it are on
# the sandbox's disk, as every other agent's are.
_LOGIN_PLACE = (
    'set -eu; login="$1"; home="$2"; link="$3"; shift 3; umask 077; '
    'if test ! -d "$home" || test -L "$home"; then '
    "echo \"This chat's agent has not started in this sandbox yet. Send a message first, "
    'then sign in." >&2; exit 1; fi; '
    'mkdir -p -- "$login"; '
    'find "${login%/*}" -mindepth 1 -maxdepth 1 ! -name "${login##*/}" -exec rm -rf -- {} +; '
    'while test "$1" != "--"; do '
    'name="$1"; shift; file="$home/$name"; '
    'if test "$link" = 1; then '
    'if test "$(readlink -- "$file" || true)" != "$login/$name"; then '
    'rm -f -- "$file"; ln -s -- "$login/$name" "$file"; fi; '
    'else rm -f -- "$file"; fi; '
    'find "$home" -mindepth 1 -maxdepth 1 -name "$name.tmp.*" -exec rm -f -- {} +; '
    "done; shift; "
    'while test "$1" != "--"; do '
    'dir="$1"; shift; mkdir -p -- "$home/$dir" "$login/${dir%/*}"; '
    'if test "$(readlink -- "$login/$dir" || true)" != "$home/$dir"; then '
    'rm -rf -- "$login/$dir"; ln -s -- "$home/$dir" "$login/$dir"; fi; '
    "done; "
    'shift; exec "$@"'
)


# Around the CLI's own login command, for an agent whose sign-in a deployment
# may keep: once the command succeeds, the chat's marker says where its new
# login comes from (``cloud_agent_shared.kept_logins``): a sign-in to keep,
# where the deployment keeps the agent's sign-ins, or none, the chat's own.
# A login command that fails leaves the marker as it was.
_MARK_AFTER = (
    'marker="$1"; mark="$2"; shift 2; "$@" || exit; rm -f -- "$marker"; '
    'test -z "$mark" || { umask 077; printf %s "$mark" > "$marker"; }'
)


class SubscriptionSignInRequired(DriverError):
    """The member's CLI holds no login of its owner's: the turn cannot start.

    Its message is what the owner reads on the failed turn. It ends with the
    machine-readable reason, so the web app can offer sign-in next to it.
    """

    def __init__(self, vendor: SubscriptionVendor, *, kept: bool = False) -> None:
        """Name the agent, the account, the way to sign in and how long it lasts.

        ``kept``: the deployment keeps the owner's sign-in across their chats,
        so one sign-in serves them all.
        """
        lasts = (
            "Your other chats then start signed in too."
            if kept
            else "A sign-in lasts while this chat's sandbox runs."
        )
        super().__init__(
            f"{vendor.agent} is not signed in to {vendor.account} in this chat. Open this "
            f"chat's Terminal tab, choose Sign in to {vendor.account}, finish signing in "
            f"there, and send your message again. {lasts} ({SIGN_IN_REQUIRED})"
        )
        self.vendor = vendor


def required_vendor(runtime_id: str) -> SubscriptionVendor:
    """The vendor ``runtime_id`` signs in to; a runtime without one cannot run on a subscription."""
    vendor = subscription_vendor(runtime_id)
    if vendor is None:
        raise DriverError(f"{runtime_id} cannot run on its own vendor sign-in")
    return vendor


def member_login_dir(slot_id: int, thread_id: str) -> str:
    """Where a member's vendor login is kept: on its own tmpfs, one directory per chat.

    The slot's tmpfs is the member UID's alone (mode 0700) and is not part of
    the sandbox's disk, so no checkpoint, archive, deletion backup or Fork
    copy reads it. It is empty again whenever the sandbox starts.
    """
    if not 0 <= slot_id < MAX_RESIDENT_SLOTS or not thread_id:
        raise DriverError("a vendor login needs its member's slot and chat")
    key = hashlib.sha256(thread_id.encode("utf-8")).hexdigest()
    return f"{MEMBER_TMPFS_ROOT}/{slot_id}/logins/{key}"


def login_env(vendor: SubscriptionVendor, login_dir: str) -> dict[str, str]:
    """What tells a CLI where in the member's login dir its login is kept.

    The directory itself for a CLI that keeps its login in a directory it is
    given, the login file in that directory for one that is given its file,
    and nothing for one whose login files are links into the directory.
    """
    if vendor.login_dir_env:
        return {vendor.login_dir_env: login_dir}
    if vendor.login_file_env:
        return {vendor.login_file_env: f"{login_dir}/{vendor.credential_files[0]}"}
    return {}


def login_place_argv(
    vendor: SubscriptionVendor, *, home: str, login_dir: str, argv: list[str]
) -> list[str]:
    """``argv``, run once the member's login is where :data:`_LOGIN_PLACE` keeps it."""
    link = "0" if vendor.login_dir_env or vendor.login_file_env else "1"
    return [
        "/bin/sh",
        "-c",
        _LOGIN_PLACE,
        "sh",
        login_dir,
        home,
        link,
        *vendor.credential_files,
        "--",
        *vendor.session_dirs,
        "--",
        *argv,
    ]


def member_cli_env(
    vendor: SubscriptionVendor, env: dict[str, str], login_dir: str
) -> dict[str, str]:
    """The part of a member's launch environment its CLI's own commands need.

    The member's HOME and PATH (with the pinned CLI first), the private home
    the platform points the CLI at, and where its login is kept. Nothing that
    would outrank the login, and no other credential.
    """
    home = env.get(vendor.home_env)
    if not home:
        raise DriverError(f"{vendor.agent} has no private home to keep its sign-in in")
    passed = {name: env[name] for name in _PASSED_ON if env.get(name)}
    return {**passed, **dict(vendor.cli_env), vendor.home_env: home, **login_env(vendor, login_dir)}


def member_vendor_home(runtime_id: str, slot_id: int, thread_id: str) -> str:
    """The private home a member's CLI keeps its state, and so its login, in.

    The same directory its launch points the CLI at: Claude Code's per-member
    config dir, and Grok Build's, Muse Code's and Antigravity's per-chat
    homes, under the slot's home; Codex's per-member home in its private
    collection.
    """
    if runtime_id == "claude-code":
        return claude_member_config_dir(slot_id, thread_id)
    if runtime_id == "grok":
        return grok_member_home(slot_id, thread_id)
    if runtime_id == "muse":
        return muse_member_home(slot_id, thread_id)
    if runtime_id == "antigravity":
        return antigravity_member_home(slot_id, thread_id)
    root = PRIVATE_MEMBER_STATE_ROOTS.get(runtime_id)
    if root is None or not thread_id:
        raise DriverError(f"{runtime_id} has no private home to keep its sign-in in")
    return f"{root}/{hashlib.sha256(thread_id.encode('utf-8')).hexdigest()}"


def require_signed_in(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    *,
    runtime_id: str,
    binary: str,
    env: dict[str, str],
    slot_id: int,
    thread_id: str,
    user_uid: int,
    user_gid: int,
    kept: bool = False,
) -> dict[str, str]:
    """Refuse to start a member's CLI that its owner has not signed in; else its env.

    Puts the login's place in order, then runs the CLI's own status command as
    the member, with the member's own home: exit status 0 is signed in,
    anything else is not. The output is not read and not kept. ``kept``: the
    deployment keeps the owner's sign-in, which the refusal says. A CLI with no
    status command has its login's place put in order, and its session says
    itself, when it starts, whether anyone is signed in. One that keeps its
    login in a file it is given (Grok Build) is first refused when that file is
    absent or empty, without reading it: starting the CLI, which takes seconds,
    would only end in its session's refusal. Returns
    the CLI's launch environment ``env`` with where its login is kept, and
    without any variable that would outrank it (``clear_env``), wherever in
    the launch it came from.
    """
    vendor = required_vendor(runtime_id)
    login_dir = member_login_dir(slot_id, thread_id)
    cli_env = member_cli_env(vendor, env, login_dir)
    result = manager.exec_capture(
        spec,
        login_place_argv(
            vendor,
            home=cli_env[vendor.home_env],
            login_dir=login_dir,
            argv=_status_argv(vendor, binary, login_dir),
        ),
        env=cli_env,
        timeout_s=STATUS_TIMEOUT_S,
        user_uid=user_uid,
        user_gid=user_gid,
    )
    if result.returncode != 0:
        if not vendor.status and result.returncode != _NO_LOGIN_FILE:
            raise DriverError(f"{vendor.agent}'s sign-in could not be put in place in its sandbox")
        raise SubscriptionSignInRequired(vendor, kept=kept)
    passed = {name: value for name, value in env.items() if name not in vendor.clear_env}
    return {**passed, **login_env(vendor, login_dir)}


def _status_argv(vendor: SubscriptionVendor, binary: str, login_dir: str) -> list[str]:
    """What :func:`require_signed_in` runs once the login's place is in order.

    The CLI's own status command. Without one, for a CLI given its login file
    (``login_file_env``), a test that the file is there, a file and not empty, which
    exits :data:`_NO_LOGIN_FILE` when it is not; for any other, nothing.
    """
    if vendor.status:
        return [binary, *vendor.status]
    if vendor.login_file_env:
        return [
            "/bin/sh",
            "-c",
            f'test -f "$1" && test -s "$1" || exit {_NO_LOGIN_FILE}',
            "sh",
            f"{login_dir}/{vendor.credential_files[0]}",
        ]
    return ["true"]


def sign_in_argv(runtime_id: str, binary: str, login_dir: str) -> list[str]:
    """The CLI's own login command, exactly as its vendor documents it.

    With its flag naming the member's login dir, for a CLI that keeps part of
    its state, the login included, where a flag says (``login_dir_flag``).
    """
    vendor = required_vendor(runtime_id)
    flag = [vendor.login_dir_flag, login_dir] if vendor.login_dir_flag else []
    return [binary, *vendor.login, *flag]


def sign_in_spec(base_env: dict[str, str], sign_in: TerminalSignIn) -> SandboxSpec:
    """The terminal a member signs in with: its CLI's login, as that member, in its home.

    The pinned CLI first on PATH, as when the member's CLI starts, so the
    login is written in the format that CLI reads, to where the member's CLI
    will look for it (:func:`member_login_dir`). Nothing that would outrank
    the login, and no credential of any kind: the terminal starts with none.
    """
    from cloud_agent_host.runtimes import get_runtime

    vendor = required_vendor(sign_in.runtime_id)
    path = SANDBOX_PATH
    if sign_in.runtime_version:
        path = f"{runtime_bin_dir(sign_in.runtime_id, sign_in.runtime_version)}:{path}"
    home = member_vendor_home(sign_in.runtime_id, sign_in.slot_id, sign_in.thread_id)
    login_dir = member_login_dir(sign_in.slot_id, sign_in.thread_id)
    env = {
        **{name: base_env[name] for name in ("LANG", "LC_ALL") if base_env.get(name)},
        "TERM": "xterm-256color",
        "HOME": f"/home/agent-member-{sign_in.slot_id}",
        "PATH": path,
        **dict(vendor.cli_env),
        vendor.home_env: home,
        **login_env(vendor, login_dir),
    }
    command = sign_in_argv(sign_in.runtime_id, get_runtime(sign_in.runtime_id).binary, login_dir)
    if vendor.kept_login_file:
        command = [
            "/bin/sh",
            "-c",
            _MARK_AFTER,
            "sh",
            f"{login_dir}/{KEPT_LOGIN_MARKER}",
            KEPT_LOGIN_NEW if sign_in.keep else "",
            *command,
        ]
    return SandboxSpec(
        argv=login_place_argv(vendor, home=home, login_dir=login_dir, argv=command),
        workdir=CHAT_WORKDIR,
        env=env,
        member_slot=sign_in.slot_id,
    )


__all__ = [
    "STATUS_TIMEOUT_S",
    "SubscriptionSignInRequired",
    "login_env",
    "login_place_argv",
    "member_cli_env",
    "member_login_dir",
    "member_vendor_home",
    "require_signed_in",
    "required_vendor",
    "sign_in_argv",
    "sign_in_spec",
]
