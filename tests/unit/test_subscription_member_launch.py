"""A member on its owner's own vendor sign-in: no key, and a login kept off the sandbox's disk."""

from __future__ import annotations

import hashlib
import os
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import ValidationError

from cloud_agent_host.cli_connection import (
    ExactBaseUrl,
    RuntimeConnectionUnsupportedError,
    RuntimeMCPConfig,
    SubscriptionBaseUrl,
    connection_base_url,
)
from cloud_agent_host.container.chat_sandbox_models import SIGN_IN_ENV
from cloud_agent_host.container.sandbox import SandboxError, runtime_bin_dir
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.launch.facets import ResidentLaunch, launch_facets
from cloud_agent_host.launch.inference import InferenceFacet
from cloud_agent_host.resident.resident_launch_config import resident_launch
from cloud_agent_host.resident.resident_transport import _login_entries
from cloud_agent_host.runtimes import ClaudeCodeRuntime, CodexRuntime, GrokRuntime
from cloud_agent_host.runtimes.base import MCP_TOKEN_ENV, RuntimeMCPUnavailableError
from cloud_agent_host.subscription_sign_in import (
    _LOGIN_PLACE,
    SubscriptionSignInRequired,
    member_login_dir,
    require_signed_in,
    sign_in_spec,
)
from cloud_agent_shared.contract.manager_start import SharedResidentLaunchConfig
from cloud_agent_shared.contract.manager_terminals import TerminalCreateRequest, TerminalSignIn
from cloud_agent_shared.model_connections import ModelConnectionAccess
from cloud_agent_shared.subscriptions import (
    ANTIGRAVITY_SUBSCRIPTION,
    CLAUDE_SUBSCRIPTION,
    CODEX_SUBSCRIPTION,
    GROK_SUBSCRIPTION,
    SIGN_IN_REQUIRED,
    SUBSCRIPTION_VENDORS,
    subscription_runtime,
)

if TYPE_CHECKING:
    from pathlib import Path

_THREAD = "athr_1"
_KEY = hashlib.sha256(_THREAD.encode()).hexdigest()
#: Every name a credential could reach a CLI by; a sign-in carries none.
_CREDENTIAL_NAMES = {name for vendor in SUBSCRIPTION_VENDORS.values() for name in vendor.clear_env}


def _access(runtime: str = "codex", **changes: Any) -> ModelConnectionAccess:
    fields: dict[str, Any] = {
        "connection_id": f"sub_{runtime}",
        "revision": 1,
        "base_url": "https://chatgpt.com",
        "protocol": "responses",
        "subscription": True,
        **changes,
    }
    return ModelConnectionAccess(**fields)


def test_a_source_id_names_only_an_agent_that_has_a_vendor_sign_in() -> None:
    assert subscription_runtime("sub_codex") == "codex"
    assert subscription_runtime("sub_claude-code") == "claude-code"
    assert subscription_runtime("sub_opencode") is None
    assert subscription_runtime("mconn_" + "0" * 32) is None
    assert subscription_runtime(None) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"api_key": "sk-owner"},
        {"relayed": True},
        {"revision": 2},
        {"connection_id": "sub_opencode"},
        # A subscription's id is never a connection's, nor the other way round.
        {"subscription": False},
        {"connection_id": "mconn_" + "0" * 32},
    ],
)
def test_a_subscription_access_carries_nothing_of_the_vendor(changes) -> None:
    with pytest.raises(ValidationError):
        _access(**changes)


def test_the_login_is_kept_on_the_members_own_tmpfs_one_directory_per_chat() -> None:
    assert member_login_dir(3, _THREAD) == f"/run/agent-members/3/logins/{_KEY}"
    for slot, thread in ((-1, _THREAD), (128, _THREAD), (0, "")):
        with pytest.raises(Exception, match="slot and chat"):
            member_login_dir(slot, thread)


def _place(
    tmp_path, link: str, files: list[str], *argv: str, home=None, dirs: tuple[str, ...] = ()
) -> subprocess.CompletedProcess[str]:
    home = tmp_path / "home" if home is None else home
    return subprocess.run(
        [
            "/bin/sh",
            "-c",
            _LOGIN_PLACE,
            "sh",
            str(tmp_path / "run" / "logins" / "chat"),
            str(home),
            link,
            *files,
            "--",
            *dirs,
            "--",
            *(argv or ("true",)),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def home(tmp_path):
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


def test_a_login_file_in_the_home_becomes_a_link_into_the_login_dir(tmp_path, home) -> None:
    logins = tmp_path / "run" / "logins"
    (home / "auth.json").write_text("left on the disk")
    (logins / "deleted-chat").mkdir(parents=True)
    (logins / "deleted-chat" / "auth.json").write_text("another chat's")

    assert _place(tmp_path, "1", ["auth.json"]).returncode == 0

    assert os.readlink(home / "auth.json") == str(logins / "chat" / "auth.json")
    assert (logins / "chat").stat().st_mode & 0o777 == 0o700
    # The slot's earlier chats keep no login here.
    assert sorted(path.name for path in logins.iterdir()) == ["chat"]
    # A link already in place is left as it is; one elsewhere is replaced.
    first = os.lstat(home / "auth.json").st_ino
    assert _place(tmp_path, "1", ["auth.json"]).returncode == 0
    assert os.lstat(home / "auth.json").st_ino == first
    os.unlink(home / "auth.json")
    os.symlink("/run/agent-members/9/logins/x/auth.json", home / "auth.json")
    assert _place(tmp_path, "1", ["auth.json"]).returncode == 0
    assert os.readlink(home / "auth.json") == str(logins / "chat" / "auth.json")


@pytest.mark.parametrize("linked", ["logins", "logins/chat"])
def test_a_link_where_the_login_dir_should_be_is_replaced_never_followed(
    tmp_path, home, linked
) -> None:
    run, disk = tmp_path / "run", tmp_path / "disk"
    (disk / "other").mkdir(parents=True)
    (run / linked).parent.mkdir(parents=True)
    (run / linked).symlink_to(disk)
    sign_in = ("sh", "-c", 'printf "the login" > "$1"', "sh", str(home / "auth.json"))

    assert _place(tmp_path, "1", ["auth.json"], *sign_in).returncode == 0

    assert [path.name for path in disk.rglob("*")] == ["other"]
    login = run / "logins" / "chat"
    assert login.resolve() == login
    assert (login / "auth.json").read_text() == "the login"
    assert login.stat().st_mode & 0o777 == 0o700


def test_a_login_and_an_open_sign_in_in_a_real_login_dir_stay(tmp_path, home) -> None:
    login = tmp_path / "run" / "logins" / "chat"
    (login / ".sign-in.a1b2c3").mkdir(parents=True)
    (login / ".sign-in.a1b2c3" / "auth.json").write_text("half done")
    (login / "auth.json").write_text("the login")

    assert _place(tmp_path, "1", ["auth.json"]).returncode == 0

    assert (login / "auth.json").read_text() == "the login"
    assert (login / ".sign-in.a1b2c3" / "auth.json").read_text() == "half done"


def test_a_cli_that_keeps_its_login_in_the_dir_leaves_none_in_the_home(tmp_path, home) -> None:
    (home / ".credentials.json").write_text("left on the disk")
    (home / ".credentials.json.tmp.1a2b3c4d").write_text("an unfinished write")
    (home / "settings.json").write_text("kept")

    assert _place(tmp_path, "0", [".credentials.json"]).returncode == 0

    assert sorted(path.name for path in home.iterdir()) == ["settings.json"]
    # The command answers for the whole step.
    assert _place(tmp_path, "0", [".credentials.json"], "false").returncode == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a directory of mode 0")
@pytest.mark.parametrize("mode", [0o000, 0o400, 0o100])
def test_a_cli_is_not_started_over_sessions_it_cannot_list(tmp_path, home, mode) -> None:
    sessions = home / "antigravity-cli" / "conversations"
    sessions.mkdir(parents=True)
    dirs = ("antigravity-cli/conversations",)

    sessions.chmod(mode)
    refused = _place(tmp_path, "0", [], "echo", "started", dirs=dirs)
    sessions.chmod(0o700)

    assert (refused.returncode, refused.stdout) == (78, "")
    assert refused.stderr == "This chat's sessions cannot be read now.\n"
    with pytest.raises(DriverError, match="cannot read this chat's sessions"):
        require_signed_in(
            _Manager(refused.returncode),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            runtime_id="antigravity",
            binary="agy",
            env=_cli_env(ANTIGRAVITY_SUBSCRIPTION),
            slot_id=2,
            thread_id=_THREAD,
            user_uid=11003,
            user_gid=10001,
        )
    assert _place(tmp_path, "0", [], "echo", "started", dirs=dirs).stdout == "started\n"


def test_sessions_kept_beside_the_login_are_links_into_the_home(tmp_path, home) -> None:
    logins = tmp_path / "run" / "logins"
    dirs = ("antigravity-cli/conversations", "antigravity-cli/brain")
    # Another chat this slot held: its login dir links to its own home.
    other_home = tmp_path / "other-home"
    (other_home / "antigravity-cli" / "conversations").mkdir(parents=True)
    (other_home / "antigravity-cli" / "conversations" / "c1.pb").write_text("kept")
    (logins / "deleted-chat" / "antigravity-cli").mkdir(parents=True)
    os.symlink(
        other_home / "antigravity-cli" / "conversations",
        logins / "deleted-chat" / "antigravity-cli" / "conversations",
    )

    assert _place(tmp_path, "0", [], dirs=dirs).returncode == 0

    login = logins / "chat"
    for name in dirs:
        assert os.readlink(login / name) == str(home / name)
        assert (home / name).is_dir()
        assert (home / name).stat().st_mode & 0o777 == 0o700
    # What the CLI writes there is in the home, on the sandbox's disk.
    (login / dirs[0] / "c2.pb").write_text("a session")
    assert (home / dirs[0] / "c2.pb").read_text() == "a session"
    # Removing the earlier chat's login never followed its link into a home.
    assert sorted(path.name for path in logins.iterdir()) == ["chat"]
    assert (other_home / "antigravity-cli" / "conversations" / "c1.pb").read_text() == "kept"
    # A link in place is left as it is; anything else there becomes the link.
    first = os.lstat(login / dirs[0]).st_ino
    os.unlink(login / dirs[1])
    (login / dirs[1]).mkdir()
    assert _place(tmp_path, "0", [], dirs=dirs).returncode == 0
    assert os.lstat(login / dirs[0]).st_ino == first
    assert os.readlink(login / dirs[1]) == str(home / dirs[1])


def test_nothing_runs_for_a_member_that_never_started_here(tmp_path) -> None:
    ran = tmp_path / "ran"
    placed = _place(tmp_path, "0", [".credentials.json"], "touch", str(ran), home=tmp_path / "no")
    assert placed.returncode == 1 and "Send a message first" in placed.stderr
    assert not ran.exists()


class _Manager:
    def __init__(self, returncode: int) -> None:
        self.returncode = returncode
        self.calls: list[dict[str, Any]] = []

    def exec_capture(self, spec, argv, **options):
        self.calls.append({"argv": argv, **options})
        return SimpleNamespace(returncode=self.returncode, stdout="", stderr="")


def _cli_env(vendor) -> dict[str, str]:
    return {
        "HOME": "/home/agent-member-2",
        "PATH": "/opt/agent-runtimes/x/bin:/usr/bin",
        vendor.home_env: f"/state/{_KEY}",
        MCP_TOKEN_ENV: "mcp-token",
        "ANTHROPIC_API_KEY": "sk-never",
        "OPENAI_API_KEY": "sk-never",
        "XAI_API_KEY": "xai-never",
        "META_API_KEY": "meta-never",
    }


@pytest.mark.parametrize("vendor", list(SUBSCRIPTION_VENDORS.values()), ids=lambda v: v.runtime)
def test_a_member_starts_only_once_its_own_cli_says_it_is_signed_in(vendor) -> None:
    manager = _Manager(0)
    env = _cli_env(vendor)
    launched = require_signed_in(
        manager,  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        runtime_id=vendor.runtime,
        binary="cli",
        env=env,
        slot_id=2,
        thread_id=_THREAD,
        user_uid=11003,
        user_gid=10001,
    )
    (call,) = manager.calls
    login_dir = f"/run/agent-members/2/logins/{_KEY}"
    assert call["argv"][:3] == ["/bin/sh", "-c", _LOGIN_PLACE]
    assert call["argv"][4:6] == [login_dir, f"/state/{_KEY}"]
    # Grok Build has no status command: only whether its login file is there is
    # tested, and its session says the rest. Muse Code and Antigravity, given no
    # login file, have their sessions say it all.
    if vendor.status:
        status = ["cli", *vendor.status]
    elif vendor.login_file_env:
        status = [
            "/bin/sh",
            "-c",
            'test -f "$1" && test -s "$1" || exit 79',
            "sh",
            f"{login_dir}/auth.json",
        ]
    else:
        status = ["true"]
    assert call["argv"][-len(status) :] == status
    assert (call["user_uid"], call["user_gid"]) == (11003, 10001)
    # The status command gets the member's home and nothing that is a secret.
    assert not set(call["env"]) & (_CREDENTIAL_NAMES | {MCP_TOKEN_ENV})
    assert call["env"]["HOME"] == "/home/agent-member-2"
    assert all(call["env"][name] == value for name, value in vendor.cli_env)
    where = {}
    if vendor.login_dir_env:
        where = {vendor.login_dir_env: login_dir}
    if vendor.login_file_env:
        where = {vendor.login_file_env: f"{login_dir}/{vendor.credential_files[0]}"}
    assert where or vendor.runtime == "codex", "Codex's login files are links instead"
    assert all(call["env"][name] == value for name, value in where.items())
    # The launch keeps all it had but what would outrank the sign-in, wherever
    # in the launch that came from, and learns where the login is.
    kept = {name: value for name, value in env.items() if name not in vendor.clear_env}
    assert launched == {**kept, **where}


def test_a_member_not_signed_in_ends_its_turn_with_the_way_to_sign_in() -> None:
    with pytest.raises(SubscriptionSignInRequired) as refused:
        require_signed_in(
            _Manager(1),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            runtime_id="claude-code",
            binary="claude",
            env=_cli_env(CLAUDE_SUBSCRIPTION),
            slot_id=2,
            thread_id=_THREAD,
            user_uid=11003,
            user_gid=10001,
        )
    message = str(refused.value)
    assert "Sign in to Claude" in message and "Terminal tab" in message
    assert message.endswith(f"({SIGN_IN_REQUIRED})")


@pytest.mark.parametrize(
    ("runtime", "home", "login", "argv"),
    [
        (
            "claude-code",
            f"/home/agent-member-3/.claude-members/{_KEY}",
            ["0", ".credentials.json", "--"],
            ["claude", "auth", "login", "--claudeai"],
        ),
        (
            "codex",
            f"/agent-state/codex-homes/{_KEY}",
            ["1", "auth.json", "--"],
            ["codex", "login", "--device-auth"],
        ),
        (
            "grok",
            f"/home/agent-member-3/.grok-members/{_KEY}",
            ["0", "auth.json", "--"],
            ["grok", "login", "--device-auth"],
        ),
        # Muse Code's whole configuration dir is the login dir: no file to place.
        ("muse", f"/home/agent-member-3/.muse-members/{_KEY}", ["0", "--"], ["muse", "login"]),
        # Antigravity's state dir is the login dir, but for its sessions.
        (
            "antigravity",
            f"/home/agent-member-3/.antigravity-members/{_KEY}",
            [
                "0",
                "--",
                "antigravity-cli/conversations",
                "antigravity-cli/brain",
                "antigravity-cli/implicit",
            ],
            ["agy", "acp", "--login", "--gemini-dir", f"/run/agent-members/3/logins/{_KEY}"],
        ),
    ],
)
def test_a_sign_in_terminal_runs_the_cli_login_as_the_member(runtime, home, login, argv) -> None:
    sign_in = TerminalSignIn(
        runtime_id=runtime, runtime_version="1.0.0", slot_id=3, thread_id=_THREAD
    )
    spec = sign_in_spec(
        {"HOME": "/home/agent", "PATH": "/usr/bin", "LANG": "C.UTF-8", "OPENAI_API_KEY": "x"},
        sign_in,
    )
    login_dir = f"/run/agent-members/3/logins/{_KEY}"
    assert spec.member_slot == 3
    vendor = SUBSCRIPTION_VENDORS[runtime]
    place = [login_dir, home, *login, "--"]
    assert spec.argv[4 : 4 + len(place)] == place
    command = spec.argv[4 + len(place) :]
    if vendor.kept_login_file:
        # Where a deployment may keep the sign-in, a login that succeeds
        # sets the chat's marker: none here, where nothing is kept.
        assert command[:2] == ["/bin/sh", "-c"]
        assert command[3:6] == ["sh", f"{login_dir}/.kept-login", ""]
        login_command = command[6:]
        kept = sign_in_spec({"PATH": "/usr/bin"}, sign_in.model_copy(update={"keep": True}))
        assert kept.argv[-len(login_command) - 1 :] == ["new", *login_command]
        if vendor.login_signs_out:
            assert login_command[3:7] == ["sh", login_dir, "auth.json", vendor.home_env]
            login_command = login_command[7:]
        assert login_command == argv
    else:
        assert command == argv
    assert spec.env["HOME"] == "/home/agent-member-3"
    # The pinned CLI first, as when the member's CLI starts.
    assert spec.env["PATH"].startswith(f"{runtime_bin_dir(runtime, '1.0.0')}:")
    assert spec.env[vendor.home_env] == home
    expected = {"HOME", "PATH", "LANG", "TERM", vendor.home_env}
    if vendor.login_dir_env:
        assert spec.env[vendor.login_dir_env] == login_dir
        expected.add(vendor.login_dir_env)
    if vendor.login_file_env:
        assert spec.env[vendor.login_file_env] == f"{login_dir}/auth.json"
        expected.add(vendor.login_file_env)
    # The vendor's own lock to the sign-in holds for its login too.
    for name, value in vendor.cli_env:
        assert spec.env[name] == value
        expected.add(name)
    # What tells a later start of this chat's CLI that the sign-in is its own.
    assert spec.env[SIGN_IN_ENV] == login_dir
    expected.add(SIGN_IN_ENV)
    # Nothing of the host's environment but the language: no credential at all.
    assert set(spec.env) == expected


#: As ``codex login`` does (0.174.0, 0.180.0): it signs out of the login it finds first, link and
#: all, and revokes it; then it waits for its owner, and writes the new login where the link led.
_CODEX_LOGIN = """#!/bin/sh
if test -e "$CODEX_HOME/auth.json"; then echo revoked >> "$REVOKED"; fi
rm -f "$CODEX_HOME/auth.json"
test -z "$GIVEN_UP" || exit 1
echo '{"tokens": "new"}' > "$CODEX_HOME/auth.json"
"""


def _codex_sign_in(tmp_path: Path, *, given_up: bool = False) -> tuple[int, Path, Path]:
    """Run a whole Codex sign-in, its member's dirs under ``tmp_path``: exit code, home, login dir."""
    binary = tmp_path / "bin" / "codex"
    binary.parent.mkdir(exist_ok=True)
    binary.write_text(_CODEX_LOGIN)
    binary.chmod(0o755)
    sign_in = TerminalSignIn(
        runtime_id="codex", runtime_version=None, slot_id=3, thread_id=_THREAD, keep=True
    )
    spec = sign_in_spec({}, sign_in)
    home = tmp_path / spec.env["CODEX_HOME"].lstrip("/")
    login = tmp_path / member_login_dir(3, _THREAD).lstrip("/")
    home.mkdir(parents=True, exist_ok=True)

    def here(value: str) -> str:
        return value.replace("/agent-state", f"{tmp_path}/agent-state").replace(
            "/run/agent-members", f"{tmp_path}/run/agent-members"
        )

    env = {name: here(value) for name, value in spec.env.items()}
    env |= {"PATH": f"{binary.parent}:{os.environ['PATH']}", "REVOKED": str(tmp_path / "revoked")}
    env["GIVEN_UP"] = "1" if given_up else ""
    done = subprocess.run([here(arg) for arg in spec.argv], env=env, check=False)
    return done.returncode, home, login


def test_a_codex_sign_in_is_kept_where_the_chats_link_leads(tmp_path) -> None:
    for _ in range(2):
        code, home, login = _codex_sign_in(tmp_path)
        assert code == 0
        assert os.readlink(home / "auth.json") == str(login / "auth.json")
        assert (home / "auth.json").read_text() == '{"tokens": "new"}\n'
        assert (login / "auth.json").stat().st_mode & 0o777 == 0o600
        assert sorted(path.name for path in login.iterdir()) == [".kept-login", "auth.json"]
        assert (login / ".kept-login").read_text() == "new"
    # Not even a second sign-in revokes the first: the owner's other chats may still run on it.
    assert not (tmp_path / "revoked").exists()


def test_a_codex_sign_in_given_up_leaves_the_login_as_it_was(tmp_path) -> None:
    _, home, login = _codex_sign_in(tmp_path)
    (login / "auth.json").write_text("the login before")
    (login / ".kept-login").write_text("its marker")
    code, _, _ = _codex_sign_in(tmp_path, given_up=True)
    assert code == 1
    assert (home / "auth.json").read_text() == "the login before"
    assert (login / ".kept-login").read_text() == "its marker"
    assert sorted(path.name for path in login.iterdir()) == [".kept-login", "auth.json"]
    assert not (tmp_path / "revoked").exists()


def test_a_sign_in_terminal_runs_nothing_else() -> None:
    sign_in = {"runtime_id": "codex", "slot_id": 1, "thread_id": _THREAD}
    with pytest.raises(ValidationError):
        TerminalSignIn(**{**sign_in, "slot_id": 128})
    with pytest.raises(ValidationError):
        TerminalSignIn(**{**sign_in, "argv": ["sh"]})
    assert TerminalCreateRequest(sign_in=sign_in).sign_in is not None  # type: ignore[arg-type]


def test_a_fork_copies_no_login_into_its_childs_home() -> None:
    assert _login_entries("codex") == "|auth.json"
    assert _login_entries("opencode") == ""


def test_claude_code_runs_on_the_stored_login_with_no_key_or_address() -> None:
    argv, env = ClaudeCodeRuntime().prepare_live(
        workdir="/workspace",
        model="opus",
        model_base_url=SubscriptionBaseUrl("https://api.anthropic.com"),
        credential="",
        config_dir=f"/home/agent-member-1/.claude-members/{_KEY}",
        mcp_config=RuntimeMCPConfig(
            server_ids=("notion",), base_url="http://mcp.local:9", credential="mcp-token"
        ),
    )
    assert env["CLAUDE_CONFIG_DIR"] == f"/home/agent-member-1/.claude-members/{_KEY}"
    assert not set(env) & set(CLAUDE_SUBSCRIPTION.clear_env)
    assert env[MCP_TOKEN_ENV] == "mcp-token"
    # The plan's own tool choices stay the CLI's; the session still takes no
    # message but the driver's.
    assert not {
        "CLAUDE_CODE_DISABLE_1M_CONTEXT",
        "ENABLE_TOOL_SEARCH",
        "CLAUDE_CODE_ENABLE_TODO_TOOLS",
    } & set(env)
    assert '{"crossSessionInbound": "refuse"}' in argv
    assert "api.anthropic.com" not in " ".join(argv)
    with pytest.raises(RuntimeConnectionUnsupportedError):
        ClaudeCodeRuntime().prepare_live(
            workdir="/workspace",
            model="opus",
            model_base_url=SubscriptionBaseUrl("https://api.anthropic.com"),
            credential="",
        )


def test_codex_runs_its_own_openai_provider_on_the_chatgpt_login() -> None:
    argv, env = CodexRuntime().prepare_live(
        workdir="/workspace",
        model="gpt-5.5",
        model_base_url=SubscriptionBaseUrl("https://chatgpt.com"),
        credential="",
        session_state_dir=f"/agent-state/codex-homes/{_KEY}",
    )
    assert argv[-1] == "app-server"
    assert 'model_provider="openai"' in argv and 'forced_login_method="chatgpt"' in argv
    assert "features.unbounded_connection_retries=false" in argv
    assert "features.default_mode_request_user_input=true" in argv
    assert env["CODEX_HOME"] == f"/agent-state/codex-homes/{_KEY}"
    assert not set(env) & set(CODEX_SUBSCRIPTION.clear_env)
    assert "chatgpt.com" not in " ".join(argv)


def _grok_live(**changes: Any) -> tuple[list[str], dict[str, str]]:
    arguments: dict[str, Any] = {
        "workdir": "/workspace",
        "model": "grok-4.6",
        "model_base_url": SubscriptionBaseUrl("https://cli-chat-proxy.grok.com"),
        "credential": "",
        "config_dir": f"/home/agent-member-1/.grok-members/{_KEY}",
    }
    return GrokRuntime().prepare_live(**{**arguments, **changes})


def test_grok_build_runs_on_the_stored_login_with_no_key_or_address() -> None:
    argv, env = _grok_live()
    assert argv == [
        "grok",
        "agent",
        "--no-leader",
        "--always-approve",
        "--model",
        "grok-4.6",
        "stdio",
    ]
    assert env["GROK_HOME"] == f"/home/agent-member-1/.grok-members/{_KEY}"
    # Its own lock: no API key whatever its config says, and no self-update.
    assert env["GROK_DISABLE_API_KEY_AUTH"] == "1"
    assert env["GROK_DISABLE_AUTOUPDATER"] == "1"
    # Nobody is at the sandbox to answer a question in the middle of a turn.
    assert env["GROK_ASK_USER_QUESTION"] == "0"
    assert not set(env) & set(GROK_SUBSCRIPTION.clear_env)


@pytest.mark.parametrize(
    ("changes", "refusal"),
    [
        # A connection: Grok Build speaks no protocol one offers.
        (
            {"model_base_url": ExactBaseUrl("http://gateway:8080"), "credential": "agr.fake.fake"},
            RuntimeConnectionUnsupportedError,
        ),
        # No private home to find its login in.
        ({"config_dir": None}, RuntimeConnectionUnsupportedError),
        # No MCP relay yet: tools it cannot reach must not be promised.
        (
            {
                "mcp_config": RuntimeMCPConfig(
                    server_ids=("notion",), base_url="http://mcp.local:9", credential="mcp-token"
                )
            },
            RuntimeMCPUnavailableError,
        ),
    ],
)
def test_grok_build_runs_on_nothing_but_its_owners_own_sign_in(changes, refusal) -> None:
    with pytest.raises(refusal):
        _grok_live(**changes)


def test_grok_build_has_its_login_put_in_place_and_its_session_says_the_rest() -> None:
    """With no status command, the place is put in order and the session decides."""
    env = _cli_env(GROK_SUBSCRIPTION)
    arguments: dict[str, Any] = {
        "runtime_id": "grok",
        "binary": "grok",
        "env": env,
        "slot_id": 2,
        "thread_id": _THREAD,
        "user_uid": 11003,
        "user_gid": 10001,
    }
    manager = _Manager(0)
    launched = require_signed_in(manager, SimpleNamespace(), **arguments)  # type: ignore[arg-type]
    (call,) = manager.calls
    login_file = f"/run/agent-members/2/logins/{_KEY}/auth.json"
    assert call["argv"][-6:] == [
        "--",
        "/bin/sh",
        "-c",
        'test -f "$1" && test -s "$1" || exit 79',
        "sh",
        login_file,
    ]
    assert launched["GROK_AUTH_PATH"] == login_file
    assert "XAI_API_KEY" not in launched
    # A place that cannot be put in order is the sandbox's failure, not a sign-in.
    with pytest.raises(DriverError, match="could not be put in place") as failed:
        require_signed_in(_Manager(1), SimpleNamespace(), **arguments)  # type: ignore[arg-type]
    assert not isinstance(failed.value, SubscriptionSignInRequired)
    # No login file at all: nobody signed in, said without starting the CLI.
    with pytest.raises(SubscriptionSignInRequired, match="Sign in to Grok"):
        require_signed_in(_Manager(79), SimpleNamespace(), **arguments)  # type: ignore[arg-type]


@pytest.mark.parametrize(("content", "returncode"), [(None, 79), ("", 79), ('{"signed": "in"}', 0)])
def test_grok_builds_login_file_is_only_tested_for_being_there(
    tmp_path, home, content, returncode
) -> None:
    """The real check, in a real shell: absent or empty is refused, and nothing is read."""
    login = tmp_path / "run" / "logins" / "chat"
    if content is not None:
        login.mkdir(parents=True)
        (login / "auth.json").write_text(content)
    manager = _Manager(0)
    require_signed_in(
        manager,  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        runtime_id="grok",
        binary="grok",
        env=_cli_env(GROK_SUBSCRIPTION),
        slot_id=2,
        thread_id=_THREAD,
        user_uid=11003,
        user_gid=10001,
    )
    (call,) = manager.calls
    # What it runs once the place is in order, aimed at this test's login dir.
    *check, _sandbox_path = call["argv"][-5:]
    placed = _place(tmp_path, "0", ["auth.json"], *check, str(login / "auth.json"))
    assert placed.returncode == returncode, placed.stderr
    assert placed.stdout == ""


def test_the_launch_url_is_typed_as_a_sign_in_before_its_protocol() -> None:
    url = connection_base_url("https://chatgpt.com", "responses", subscription=True)
    assert type(url) is SubscriptionBaseUrl


def test_a_subscription_launch_crosses_the_sandbox_manager_with_no_credential() -> None:
    body = SharedResidentLaunchConfig(
        runtime_id="codex",
        model="gpt-5.5",
        slot_id=1,
        **_access().launch_fields(),
    )
    launch = resident_launch(_THREAD, body)
    assert launch.inference_subscription == "1"
    assert launch.inference_source == "sub_codex@1"
    assert not launch.credential
    inference = next(f for f in launch_facets(launch) if isinstance(f, InferenceFacet))
    # Nothing meters a CLI that reaches its own vendor.
    assert not inference.metered and inference.subscription == "1"


@pytest.mark.parametrize(
    "changes",
    [
        {"credential": "sk-owner"},
        {"inference_relayed": "1"},
        {"inference_subscription": ""},
        {"inference_source": "mconn_" + "0" * 32 + "@1"},
    ],
)
def test_a_subscription_launch_holding_anything_else_is_refused(changes) -> None:
    fields = {"runtime_id": "codex", "model": "gpt-5.5", "slot_id": 1}
    body = SharedResidentLaunchConfig(**{**fields, **_access().launch_fields(), **changes})
    with pytest.raises((SandboxError, ValueError)):
        resident_launch(_THREAD, body)


def test_a_resident_launch_refuses_a_key_beside_a_sign_in() -> None:
    with pytest.raises(ValueError, match="no key"):
        ResidentLaunch(
            thread_id=_THREAD,
            runtime_id="codex",
            runtime_version=None,
            native_session_id=None,
            model="gpt-5.5",
            reasoning_effort=None,
            credential="sk-owner",
            inference_base_url="https://chatgpt.com",
            inference_protocol="responses",
            inference_source="sub_codex@1",
            inference_subscription="1",
        )
