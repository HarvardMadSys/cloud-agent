"""A member on its owner's own vendor sign-in: where the login is kept, and the check.

The owner signs in with the agent CLI's own login command, in a terminal that runs as the
chat's member. The login is kept on the member's own tmpfs (:func:`member_login_dir`), never in
the CLI's home: the home is on the sandbox's disk, which checkpoints, archives and deletion
backups copy. Every check and sign-in first puts the login's place in order
(:data:`_LOGIN_PLACE`), as the member. Nothing here reads the login.

See "Subscription sign-in" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_WORKDIR,
    MEMBER_TMPFS_ROOT,
    SIGN_IN_ENV,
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
from cloud_agent_shared.runtime_catalog import RUNTIME_CATALOG
from cloud_agent_shared.subscriptions import (
    SIGN_IN_REQUIRED,
    SubscriptionVendor,
    subscription_vendor,
)

if TYPE_CHECKING:
    from cloud_agent_host.cli_events.harness_event import HarnessEvent
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_shared.contract.manager_terminals import TerminalSignIn

#: How much of the CLI's own words a refusal quotes: the mark after it has to stay.
_REFUSAL_CHARS = 300
#: How long the CLI's status command may take; one may first refresh an expired login.
STATUS_TIMEOUT_S = 60.0
#: What the check passes on from the member's launch environment.
_PASSED_ON = ("HOME", "PATH", "LANG", "LC_ALL", "TERM")
#: The check's exit status when a CLI with no status command has no login file at all.
_NO_LOGIN_FILE = 79
#: Its exit status when a directory of the CLI's sessions cannot be listed.
_SESSIONS_CLOSED = 78

# Run as the member before the CLI's own command, with the member's login dir, its provider home,
# whether the login files are links (1) or must be absent from the home (0), the login file
# names, ``--``, the session dirs, ``--``, and the command. A link at the login dir or its parent
# is removed first, so that folder is on the tmpfs (a link further down, in a vendor's own
# subfolder, is not looked for). The login dir's siblings are the
# logins of chats this slot held before; only this chat's is kept. A login file in the home is on
# the sandbox's disk: it is replaced by a link into the login dir or removed, with the leftovers
# of an unfinished write. Each session dir in the login dir links to the home, on the disk. One
# that cannot be listed ends the start: Antigravity says of a session in it that there is none.
_LOGIN_PLACE = (
    'set -eu; login="$1"; home="$2"; link="$3"; shift 3; umask 077; '
    'if test ! -d "$home" || test -L "$home"; then '
    "echo \"This chat's agent has not started in this sandbox yet. Send a message first, "
    'then sign in." >&2; exit 1; fi; '
    'for place in "${login%/*}" "$login"; do '
    'if test -L "$place"; then rm -f -- "$place"; fi; done; '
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
    'if ! test -r "$home/$dir" || ! test -x "$home/$dir"; then '
    'echo "This chat\'s sessions cannot be read now." >&2; exit 78; fi; '
    'if test "$(readlink -- "$login/$dir" || true)" != "$home/$dir"; then '
    'rm -rf -- "$login/$dir"; ln -s -- "$home/$dir" "$login/$dir"; fi; '
    "done; "
    'shift; exec "$@"'
)


# Around the CLI's own login command: once it succeeds, the chat's marker says whether its new
# login is a sign-in to keep or the chat's own (``cloud_agent_shared.kept_logins``).
_MARK_AFTER = (
    'marker="$1"; mark="$2"; shift 2; "$@" || exit; rm -f -- "$marker"; '
    'test -z "$mark" || { umask 077; printf %s "$mark" > "$marker"; }'
)

# Around a login command that signs out first (``SubscriptionVendor.login_signs_out``), with the
# login dir, the login file's name and the variable that names the CLI's home. The CLI finds
# nothing to sign out of, a sign-in given up leaves the login as it was, and the new one is never
# outside the login dir. An hour after it started, one that was killed is over.
_LOGIN_APART = (
    'set -eu; login="$1"; name="$2"; home_env="$3"; shift 3; umask 077; '
    'find "$login" -mindepth 1 -maxdepth 1 -name ".sign-in.*" -mmin +60 -exec rm -rf -- {} +; '
    'new=$(mktemp -d "$login/.sign-in.XXXXXX"); trap \'rm -rf -- "$new"\' EXIT; '
    "trap 'exit 130' HUP INT TERM; "
    'env "$home_env=$new" "$@"; mv -fT -- "$new/$name" "$login/$name"'
)


class SubscriptionSignInRequired(DriverError):
    """The member's CLI holds no login its vendor accepts: the turn cannot start or go on.

    The owner reads the message on the failed turn. It ends with the machine-readable reason,
    so the web app can offer sign-in next to it.
    """

    def __init__(
        self,
        vendor: SubscriptionVendor,
        *,
        kept: bool = False,
        refused: str = "",
        over: bool = False,
    ) -> None:
        """``kept``: the deployment keeps the owner's sign-in across their chats.

        ``refused``: what a CLI that holds a login says of its refusal. The login may be good, and
        the vendor's service that renews it away, so the owner is not told that it is over, unless
        ``over``: only a new sign-in helps.
        """
        terminal = (
            f"this chat's Terminal tab, choose Sign in to {vendor.account}, finish signing in"
        )
        if refused:
            says = f"\N{LEFT DOUBLE QUOTATION MARK}{refused}\N{RIGHT DOUBLE QUOTATION MARK}"
            what_to_do = (
                f"{vendor.account} did not accept the sign-in that {vendor.agent} uses in this "
                f"chat. {vendor.agent} says: {says} "
            )
            if over:
                what_to_do += f"Open {terminal} there, and send your message again."
            else:
                what_to_do += (
                    f"Send your message again. If this goes on, open {terminal} there, and send it "
                    "once more."
                )
        else:
            what_to_do = (
                f"{vendor.agent} is not signed in to {vendor.account} in this chat. Open "
                f"{terminal} there, and send your message again."
            )
        lasts = (
            "Your other chats then start signed in too."
            if kept
            else "A sign-in lasts while this chat's sandbox runs."
        )
        super().__init__(f"{what_to_do} {lasts} ({SIGN_IN_REQUIRED})")
        self.vendor = vendor
        #: How many sign-ins the member's terminals had finished before this start.
        self.sign_ins = 0


def required_vendor(runtime_id: str) -> SubscriptionVendor:
    """The vendor ``runtime_id`` signs in to."""
    vendor = subscription_vendor(runtime_id)
    if vendor is None:
        raise DriverError(f"{runtime_id} cannot run on its own vendor sign-in")
    return vendor


def refused_sign_in(
    event: HarnessEvent, runtime_id: str, *, kept: bool, over: bool = False
) -> HarnessEvent:
    """The ``error`` a turn ended with, worded for an owner whose login was not accepted."""
    said = str(event.payload.get("text") or "").strip()[:_REFUSAL_CHARS]
    refusal = SubscriptionSignInRequired(
        required_vendor(runtime_id), kept=kept, refused=said, over=over
    )
    return replace(event, payload={**event.payload, "text": str(refusal)})


def member_login_dir(slot_id: int, thread_id: str) -> str:
    """Where a member's vendor login is kept: on its own tmpfs, one directory per chat.

    No checkpoint, archive, deletion backup or Fork copy reads the tmpfs.
    """
    if not 0 <= slot_id < MAX_RESIDENT_SLOTS or not thread_id:
        raise DriverError("a vendor login needs its member's slot and chat")
    key = hashlib.sha256(thread_id.encode("utf-8")).hexdigest()
    return f"{MEMBER_TMPFS_ROOT}/{slot_id}/logins/{key}"


def login_env(vendor: SubscriptionVendor, login_dir: str) -> dict[str, str]:
    """What tells a CLI where in the member's login dir its login is kept, unless by links."""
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

    Nothing that would outrank the login, and no other credential.
    """
    home = env.get(vendor.home_env)
    if not home:
        raise DriverError(f"{vendor.agent} has no private home to keep its sign-in in")
    passed = {name: env[name] for name in _PASSED_ON if env.get(name)}
    return {**passed, **dict(vendor.cli_env), vendor.home_env: home, **login_env(vendor, login_dir)}


def member_vendor_home(runtime_id: str, slot_id: int, thread_id: str) -> str:
    """The private home a member's CLI keeps its state in, where its launch points the CLI."""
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

    Runs the CLI's own status command as the member; its output is not read. ``kept`` only
    words the refusal. Returns ``env`` with where the login is kept, and without any variable
    that would outrank it (``clear_env``).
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
        if vendor.session_dirs and result.returncode == _SESSIONS_CLOSED:
            raise DriverError(
                f"{vendor.agent} cannot read this chat's sessions in its sandbox now. "
                "Send your message again."
            )
        if not vendor.status and result.returncode != _NO_LOGIN_FILE:
            raise DriverError(f"{vendor.agent}'s sign-in could not be put in place in its sandbox")
        raise SubscriptionSignInRequired(vendor, kept=kept)
    passed = {name: value for name, value in env.items() if name not in vendor.clear_env}
    return {**passed, **login_env(vendor, login_dir)}


def _status_argv(vendor: SubscriptionVendor, binary: str, login_dir: str) -> list[str]:
    """The CLI's own status command; without one, a test that its login file is there."""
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
    """The CLI's own login command, exactly as its vendor documents it."""
    vendor = required_vendor(runtime_id)
    flag = [vendor.login_dir_flag, login_dir] if vendor.login_dir_flag else []
    return [binary, *vendor.login, *flag]


def sign_in_spec(base_env: dict[str, str], sign_in: TerminalSignIn) -> SandboxSpec:
    """The terminal a member signs in with: its CLI's login, as that member, in its home.

    It holds no credential and nothing that would outrank the login.
    """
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
        SIGN_IN_ENV: login_dir,
    }
    binary = {entry.name: entry.binary for entry in RUNTIME_CATALOG}[sign_in.runtime_id]
    command = sign_in_argv(sign_in.runtime_id, binary, login_dir)
    if vendor.login_signs_out:
        apart = ["sh", login_dir, vendor.credential_files[0], vendor.home_env]
        command = ["/bin/sh", "-c", _LOGIN_APART, *apart, *command]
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
