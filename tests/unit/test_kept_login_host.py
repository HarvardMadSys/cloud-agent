"""The host's half of an owner's sign-in kept across their chats."""

from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
import threading
import time
from contextlib import nullcontext
from dataclasses import asdict
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.manager_wire import client_over
from tests.support.sandbox_manager_stand_ins import session_descriptor

import cloud_agent_host.kept_logins as host_kept
import cloud_agent_host.supervisor.member_sessions as member_sessions
from cloud_agent_host.claimed_job import ClaimedJob, LeaseLost
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.control_plane_client import ControlPlane
from cloud_agent_host.kept_logins import (
    KeptLoginCopy,
    mark_kept_login,
    read_kept_login,
    sync_kept_login,
    take_kept_login,
)
from cloud_agent_host.resident.resident_launch_config import resident_launch
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.subscription_sign_in import (
    _MARK_AFTER,
    SubscriptionSignInRequired,
    require_signed_in,
)
from cloud_agent_host.supervisor import member_sign_ins
from cloud_agent_host.supervisor.member_sign_ins import take_new_sign_in
from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt
from cloud_agent_shared.contract.manager_start import SharedResidentLaunchConfig
from cloud_agent_shared.kept_logins import (
    KEPT_LOGIN_MARKER,
    KEPT_LOGIN_MAX_BYTES,
    KEPT_LOGIN_NEW,
    KeptLogin,
    encode_login,
    login_digest,
)
from cloud_agent_shared.model_connections import ModelConnectionAccess
from cloud_agent_shared.subscriptions import CODEX_SUBSCRIPTION, SIGN_IN_REQUIRED

if TYPE_CHECKING:
    from cloud_agent_host.launch.facets import ResidentLaunch

_THREAD = "athr_1"
_MEMBER = {"slot_id": 2, "thread_id": _THREAD, "user_uid": 11003, "user_gid": 10001}
_KEPT_FILE = b'{"tokens": {"refresh_token": "kept-refresh-token-0123456789abcdef"}}\n'
_OWN_FILE = b'{"tokens": {"refresh_token": "own-refresh-token-0123456789abcdef"}}\n'


def _kept(
    data: bytes = _KEPT_FILE,
    runtime: str = "codex",
    previous: tuple[str, ...] = (),
    signed_in_at: int = 0,
) -> KeptLogin:
    return KeptLogin(
        runtime=runtime,
        state="kept",
        content=encode_login(data),
        digest=login_digest(data),
        previous=previous,
        signed_in_at=signed_in_at,
    )


class _Sandbox:
    """Runs each step's script here, as this user, the way a sandbox runs it as the member."""

    def __init__(self, returncode: int | None = None) -> None:
        self.returncode = returncode
        self.calls: list[dict[str, Any]] = []

    def exec_capture(self, spec, argv, **options: Any) -> subprocess.CompletedProcess[bytes]:
        self.calls.append({"argv": list(argv), **options})
        if self.returncode is not None:
            return subprocess.CompletedProcess(argv, self.returncode, b"", b"")
        return subprocess.run(
            argv,
            input=options.get("input_bytes"),
            capture_output=True,
            check=False,
            timeout=options["timeout_s"],
        )


@pytest.fixture
def login(tmp_path, monkeypatch):
    """The chat's login dir, where the member's tmpfs would hold it."""
    path = tmp_path / "run" / "logins" / "chat"
    monkeypatch.setattr(host_kept, "member_login_dir", lambda slot_id, thread_id: str(path))
    return path


def _sync(sandbox: _Sandbox, kept: KeptLogin):
    return sync_kept_login(sandbox, SimpleNamespace(), kept, **_MEMBER)  # type: ignore[arg-type]


def _read(sandbox: _Sandbox, runtime: str = "codex") -> KeptLoginCopy | None:
    return read_kept_login(sandbox, SimpleNamespace(), runtime_id=runtime, **_MEMBER)  # type: ignore[arg-type]


#: When the owner signed in here, in these tests.
_SIGNED_IN_AT = 1_700_000_000
_SENT = KEPT_LOGIN_NEW + login_digest(_OWN_FILE)


def _take(sandbox: _Sandbox) -> KeptLoginCopy | None:
    return take_kept_login(sandbox, SimpleNamespace(), runtime_id="codex", **_MEMBER)  # type: ignore[arg-type]


def _hold(login, data: bytes, marker: str | None, name: str = "auth.json") -> None:
    (login / name).parent.mkdir(parents=True, exist_ok=True)
    (login / name).write_bytes(data)
    if marker is not None:
        (login / KEPT_LOGIN_MARKER).write_text(marker)
        os.utime(login / KEPT_LOGIN_MARKER, (_SIGNED_IN_AT, _SIGNED_IN_AT))


def test_a_kept_sign_in_is_written_into_a_chat_without_one(login) -> None:
    sandbox = _Sandbox()
    kept = _kept()
    assert _sync(sandbox, kept) == "restore"
    assert (login / "auth.json").read_bytes() == _KEPT_FILE
    assert (login / KEPT_LOGIN_MARKER).read_text() == kept.digest
    # Only the member reads either, and nothing is left half written.
    assert stat.S_IMODE((login / "auth.json").stat().st_mode) == 0o600
    assert stat.S_IMODE(login.stat().st_mode) == 0o700
    assert sorted(path.name for path in login.iterdir()) == [KEPT_LOGIN_MARKER, "auth.json"]
    # The file crossed on stdin only, never in an argument, and every step ran
    # as the member from the sandbox's root.
    assert all(
        kept.content not in " ".join(call["argv"])
        and _KEPT_FILE.decode() not in " ".join(call["argv"])
        and (call["user_uid"], call["user_gid"], call["workdir"]) == (11003, 10001, "/")
        for call in sandbox.calls
    )
    assert [call.get("input_bytes") for call in sandbox.calls] == [None, _KEPT_FILE]
    # Once in place, the next start only compares.
    again = _Sandbox()
    assert _sync(again, kept) is None
    assert len(again.calls) == 1


@pytest.mark.parametrize(
    "marker", [None, KEPT_LOGIN_NEW, "kept"], ids=["own", "signed-in-here", "refreshed-here"]
)
def test_the_chats_own_login_new_sign_in_or_refresh_stays(login, marker) -> None:
    kept = _kept()
    _hold(login, _OWN_FILE, kept.digest if marker == "kept" else marker)
    assert _sync(_Sandbox(), kept) is None
    assert (login / "auth.json").read_bytes() == _OWN_FILE


def test_a_login_older_than_the_kept_one_is_replaced(login) -> None:
    held = login_digest(_OWN_FILE)
    _hold(login, _OWN_FILE, held)
    assert _sync(_Sandbox(), _kept(previous=(held,))) == "restore"
    assert (login / "auth.json").read_bytes() == _KEPT_FILE


def test_a_login_given_after_the_claim_was_made_is_not_replaced(login) -> None:
    _hold(login, _OWN_FILE, login_digest(_OWN_FILE))
    assert _sync(_Sandbox(), _kept(previous=("a" * 64,))) is None
    assert (login / "auth.json").read_bytes() == _OWN_FILE


def test_a_chat_already_holding_the_kept_one_is_only_marked(login) -> None:
    _hold(login, _KEPT_FILE, None)
    assert _sync(_Sandbox(), _kept()) == "mark"
    assert (login / KEPT_LOGIN_MARKER).read_text() == login_digest(_KEPT_FILE)


def test_a_forgotten_sign_in_goes_with_its_marker_and_a_later_one_stays(login) -> None:
    held = login_digest(_KEPT_FILE)
    forgotten = KeptLogin(runtime="codex", state="forgotten", previous=(held,))
    _hold(login, _OWN_FILE, held)
    assert _sync(_Sandbox(), forgotten) == "forget"
    assert list(login.iterdir()) == []
    # The owner signed in here since, to keep it, or as the chat's own: it stays.
    for marker in (KEPT_LOGIN_NEW, None):
        _hold(login, _OWN_FILE, marker)
        assert _sync(_Sandbox(), forgotten) is None
        assert (login / "auth.json").read_bytes() == _OWN_FILE


def test_with_nothing_kept_a_login_that_was_kept_is_kept_again(login) -> None:
    nothing = KeptLogin(runtime="codex", state="none")
    _hold(login, _OWN_FILE, login_digest(_OWN_FILE))
    assert _sync(_Sandbox(), nothing) == "renew"
    assert (login / KEPT_LOGIN_MARKER).read_text() == KEPT_LOGIN_NEW
    copy = _read(_Sandbox())
    assert copy is not None and (copy.data, copy.base) == (_OWN_FILE, None)
    # It counts as made now.
    assert abs(copy.signed_in_at - time.time()) < 60
    # A marker with no login left goes.
    (login / "auth.json").unlink()
    (login / KEPT_LOGIN_MARKER).write_text(login_digest(_OWN_FILE))
    assert _sync(_Sandbox(), nothing) == "forget"
    assert list(login.iterdir()) == []


def test_muse_code_takes_in_its_login_file_and_nothing_of_its_configuration(login) -> None:
    (login / "muse").mkdir(parents=True)
    (login / "muse" / "settings.json").write_text('{"endpoint": "the chat\'s own"}')
    assert _sync(_Sandbox(), _kept(runtime="muse")) == "restore"
    assert (login / "muse" / "auth.json").read_bytes() == _KEPT_FILE
    assert (login / "muse" / "settings.json").read_text() == '{"endpoint": "the chat\'s own"}'
    assert _read(_Sandbox(), "muse") is None


def test_a_link_where_the_login_should_be_is_replaced_never_followed(login, tmp_path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("the sandbox's disk")
    login.mkdir(parents=True)
    (login / "auth.json").symlink_to(outside)
    # A linked login is no login: it is neither compared nor copied out.
    assert _read(_Sandbox()) is None
    assert _sync(_Sandbox(), _kept()) == "restore"
    assert outside.read_text() == "the sandbox's disk"
    assert not (login / "auth.json").is_symlink()
    assert (login / "auth.json").read_bytes() == _KEPT_FILE


def test_a_link_where_a_login_dir_should_be_is_replaced_never_followed(login, tmp_path) -> None:
    disk = tmp_path / "disk"
    disk.mkdir()
    login.parent.mkdir(parents=True)
    login.symlink_to(disk)
    assert _sync(_Sandbox(), _kept()) == "restore"
    assert list(disk.iterdir()) == []
    assert login.is_dir() and not login.is_symlink()
    muse_disk = tmp_path / "muse-disk"
    muse_disk.mkdir()
    (login / "muse").symlink_to(muse_disk)
    assert _sync(_Sandbox(), _kept(runtime="muse")) == "restore"
    assert list(muse_disk.iterdir()) == []
    assert (login / "muse" / "auth.json").read_bytes() == _KEPT_FILE


def test_a_link_where_the_logins_should_be_is_replaced_never_followed(login, tmp_path) -> None:
    disk = tmp_path / "disk"
    disk.mkdir()
    login.parent.parent.mkdir(parents=True)
    login.parent.symlink_to(disk)
    assert _sync(_Sandbox(), _kept()) == "restore"
    assert list(disk.iterdir()) == []
    assert login.resolve() == login
    assert (login / "auth.json").read_bytes() == _KEPT_FILE


def test_a_kept_sign_in_leaves_what_else_a_real_logins_dir_holds(login) -> None:
    other = login.parent / "other-chat" / "auth.json"
    open_sign_in = login / ".sign-in.a1b2c3" / "auth.json"
    for path in (other, open_sign_in):
        path.parent.mkdir(parents=True)
        path.write_bytes(_OWN_FILE)
    assert _sync(_Sandbox(), _kept()) == "restore"
    assert (login / "auth.json").read_bytes() == _KEPT_FILE
    assert other.read_bytes() == open_sign_in.read_bytes() == _OWN_FILE


def test_the_end_of_a_turn_copies_out_only_a_new_sign_in_or_a_refresh(login) -> None:
    assert _read(_Sandbox()) is None
    # The chat's own login, made where nothing was kept: never read.
    _hold(login, _OWN_FILE, None)
    own = _Sandbox()
    assert _read(own) is None
    assert own.calls and not any(_OWN_FILE.decode() in str(call) for call in own.calls)
    # The owner signed in here to keep it: no base.
    _hold(login, _OWN_FILE, KEPT_LOGIN_NEW)
    copy = _read(_Sandbox())
    assert copy == KeptLoginCopy(_OWN_FILE, login_digest(_OWN_FILE), None, _SIGNED_IN_AT)
    assert _OWN_FILE.decode() not in repr(copy)
    # Unchanged since the chat took or gave it: nothing to send.
    (login / KEPT_LOGIN_MARKER).write_text(login_digest(_OWN_FILE))
    assert _read(_Sandbox()) is None
    # A refresh of the kept one: based on it.
    (login / KEPT_LOGIN_MARKER).write_text(login_digest(_KEPT_FILE))
    assert _read(_Sandbox()).base == login_digest(_KEPT_FILE)
    # A marker that is neither a digest nor a new sign-in's is no marker.
    for marker in ("garbage\n" + "a" * 64, "a" * 63, "NEW", "news", "new" + "a" * 63, ""):
        (login / KEPT_LOGIN_MARKER).write_text(marker)
        assert _read(_Sandbox()) is None, marker


def test_a_file_its_cli_is_rewriting_is_not_copied_out(login) -> None:
    # Cut short, or emptied, as the CLI rewrites it in place: the next turn's end reads it again.
    for torn in (_OWN_FILE[: len(_OWN_FILE) // 2], b" ", b"{}"):
        _hold(login, torn, KEPT_LOGIN_NEW)
        assert _read(_Sandbox()) is None, torn
    _hold(login, _OWN_FILE, KEPT_LOGIN_NEW)
    assert _read(_Sandbox()) == KeptLoginCopy(
        _OWN_FILE, login_digest(_OWN_FILE), None, _SIGNED_IN_AT
    )


def test_a_file_larger_than_a_login_is_never_copied_out(login) -> None:
    _hold(login, b"x" * (KEPT_LOGIN_MAX_BYTES + 1), KEPT_LOGIN_NEW)
    assert _read(_Sandbox()) is None


def test_marking_records_what_the_control_plane_kept(login) -> None:
    digest, over = login_digest(_OWN_FILE), ""
    # A chat with no login dir has nothing to mark.
    mark_kept_login(_Sandbox(), SimpleNamespace(), digest=digest, over=over, **_MEMBER)  # type: ignore[arg-type]
    assert not login.exists()
    _hold(login, _OWN_FILE, None)
    mark_kept_login(_Sandbox(), SimpleNamespace(), digest=digest, over=over, **_MEMBER)  # type: ignore[arg-type]
    assert (login / KEPT_LOGIN_MARKER).read_text() == digest
    # The owner signed in after the copy was read, and the page may have taken that one already.
    for since in (KEPT_LOGIN_NEW, KEPT_LOGIN_NEW + login_digest(_KEPT_FILE)):
        _hold(login, _OWN_FILE, since)
        over = KEPT_LOGIN_NEW + digest
        mark_kept_login(_Sandbox(), SimpleNamespace(), digest=digest, over=over, **_MEMBER)  # type: ignore[arg-type]
        assert (login / KEPT_LOGIN_MARKER).read_text() == since
    for refused in ("../x", KEPT_LOGIN_NEW):
        with pytest.raises(ValueError):
            mark_kept_login(_Sandbox(), SimpleNamespace(), digest=refused, over="", **_MEMBER)  # type: ignore[arg-type]


def test_a_step_that_fails_is_a_sandbox_error(login) -> None:
    with pytest.raises(SandboxError):
        _sync(_Sandbox(returncode=1), _kept())
    with pytest.raises(SandboxError):
        _read(_Sandbox(returncode=2))
    # Exits 3 and 4 are the read's own: no login to copy out, or only the chat's own.
    assert _read(_Sandbox(returncode=3)) is None
    assert _read(_Sandbox(returncode=4)) is None
    with pytest.raises(SandboxError):
        read_kept_login(
            _Sandbox(),
            SimpleNamespace(),
            runtime_id="claude-code",
            **_MEMBER,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("command", "mark", "returncode", "marker"),
    [
        # Where the deployment keeps the agent's sign-ins: one to keep.
        ("true", KEPT_LOGIN_NEW, 0, KEPT_LOGIN_NEW),
        # Where it keeps none: the chat's own, with no marker.
        ("true", "", 0, None),
        # A login command that fails leaves the marker as it was.
        ("false", KEPT_LOGIN_NEW, 1, "a" * 64),
    ],
)
def test_a_sign_in_in_the_terminal_says_whether_it_is_kept_once_it_succeeds(
    tmp_path, command, mark, returncode, marker
) -> None:
    path = tmp_path / KEPT_LOGIN_MARKER
    path.write_text("a" * 64)
    done = subprocess.run(
        ["/bin/sh", "-c", _MARK_AFTER, "sh", str(path), mark, command], check=False
    )
    assert done.returncode == returncode
    assert (path.read_text() if path.exists() else None) == marker
    if marker == KEPT_LOGIN_NEW:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_refusal_says_one_sign_in_serves_every_chat_where_it_is_kept() -> None:
    kept = str(SubscriptionSignInRequired(CODEX_SUBSCRIPTION, kept=True))
    assert "Your other chats then start signed in too." in kept
    assert "lasts while" not in kept and kept.endswith(f"({SIGN_IN_REQUIRED})")
    alone = str(SubscriptionSignInRequired(CODEX_SUBSCRIPTION))
    assert "A sign-in lasts while this chat's sandbox runs." in alone
    with pytest.raises(SubscriptionSignInRequired, match="other chats then start signed in"):
        require_signed_in(
            _Sandbox(returncode=1),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            runtime_id="codex",
            binary="codex",
            env={"HOME": "/home/agent-member-2", "CODEX_HOME": "/state/codex"},
            kept=True,
            **_MEMBER,
        )


def _subscription(**changes: Any) -> dict[str, Any]:
    access = ModelConnectionAccess(
        connection_id="sub_codex",
        revision=1,
        base_url="https://chatgpt.com",
        protocol="responses",
        subscription=True,
    )
    return {
        "runtime_id": "codex",
        "model": "gpt-6.2-sol",
        "slot_id": 1,
        **access.launch_fields(),
        **changes,
    }


def test_a_launch_carries_a_kept_sign_in_only_on_its_own_agents_subscription() -> None:
    launch = resident_launch(
        _THREAD, SharedResidentLaunchConfig(**_subscription(kept_login=_kept()))
    )
    assert launch.kept_login == _kept()
    assert _kept().content not in repr(launch)
    for refused in (
        _subscription(kept_login=_kept(runtime="grok")),
        _subscription(
            kept_login=_kept(),
            inference_subscription="",
            inference_source="mconn_" + "0" * 32 + "@1",
        ),
    ):
        with pytest.raises((SandboxError, ValueError)):
            resident_launch(_THREAD, SharedResidentLaunchConfig(**refused))


def test_the_kept_sign_in_crosses_to_the_sandbox_manager_and_back() -> None:
    launch = resident_launch(
        _THREAD, SharedResidentLaunchConfig(**_subscription(kept_login=_kept(), keeps_sign_in=True))
    )
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=asdict(session_descriptor()))

    client_over(answer).ensure_shared_resident(_THREAD, token="lease", launch=launch)
    wire = json.loads(sent[0].content)["launch"]
    assert wire["kept_login"] == _kept().model_dump(mode="json")
    assert wire["keeps_sign_in"] is True
    assert resident_launch(_THREAD, SharedResidentLaunchConfig(**wire)).kept_login == _kept()


def test_the_upload_is_sent_whole_and_a_newer_change_or_a_lost_lease_says_so() -> None:
    copy = encode_login(_OWN_FILE)
    answers = iter(
        [
            httpx.Response(200, json={"kept": True}),
            httpx.Response(200, json={"kept": False}),
            httpx.Response(409, json={}),
        ]
    )
    seen: list[dict[str, Any]] = []

    def plane(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, **json.loads(request.content)})
        return next(answers)

    control = ControlPlane("https://control.test", "test-token")
    control.close()
    control._client = httpx.Client(timeout=30, transport=httpx.MockTransport(plane))
    control.job_id = "ajob_1"
    # The claim's kept sign-in is one of the redactor's secrets; the upload is
    # the file itself, never masked.
    control.add_secrets({"kept-login:codex": copy})
    assert control.keep_subscription_login(
        runtime="codex", content=copy, base_digest=None, signed_in_at=5
    )
    refresh = {"runtime": "codex", "content": copy, "base_digest": "a" * 64, "signed_in_at": None}
    assert not control.keep_subscription_login(**refresh)
    with pytest.raises(LeaseLost):
        control.keep_subscription_login(**refresh)
    assert seen[0] == {
        "path": "/v1/agent/worker/jobs/ajob_1/subscription-login",
        "runtime": "codex",
        "content": copy,
        "base_digest": None,
        "signed_in_at": 5,
    }


class _Supervisor:
    def __init__(self, copy: dict[str, Any], *, fail: Exception | None = None) -> None:
        self.copy = copy
        self.fail = fail
        self.calls: list[tuple[str, Any]] = []

    def capture_kept_login(self, thread_id: str, *, token: str, timeout_s: float) -> dict[str, Any]:
        self.calls.append(("capture", token))
        if self.fail is not None:
            raise self.fail
        return self.copy

    def mark_kept_login(
        self, thread_id: str, *, token: str, digest: str, over: str, timeout_s: float
    ) -> None:
        self.calls.append(("mark", digest))


class _Control:
    def __init__(self, kept: bool | Exception) -> None:
        self.kept = kept
        self.given: list[dict[str, Any]] = []

    def keep_subscription_login(self, *, timeout_s: float, **body: Any) -> bool:
        self.given.append(body)
        if isinstance(self.kept, Exception):
            raise self.kept
        return self.kept


def _turn(control: _Control, kept_login: KeptLogin | None = None) -> SimpleNamespace:
    job = ClaimedJob(
        job_id="ajob_1",
        thread_id=_THREAD,
        attempt_id=7,
        attempt_no=1,
        repo="o/n",
        base_sha="a" * 40,
        task_prompt="do it",
        runtime="codex",
        model="gpt-6.2-sol",
        worker_token="ajt.a.b",
        kept_login=kept_login,
    )
    heart = SimpleNamespace(cancel_requested=False)
    return SimpleNamespace(job=job, control=control, heart=heart)


_CHANGED = {
    "changed": True,
    "content": encode_login(_OWN_FILE),
    "digest": login_digest(_OWN_FILE),
    "base": None,
    "signed_in_at": _SIGNED_IN_AT,
    "marker": KEPT_LOGIN_NEW + login_digest(_OWN_FILE),
}


def test_the_end_of_a_turn_gives_a_changed_login_and_marks_it_once_kept() -> None:
    supervisor, control = _Supervisor(_CHANGED), _Control(True)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), supervisor, "lease")  # type: ignore[arg-type]
    assert control.given == [
        {
            "runtime": "codex",
            "content": _CHANGED["content"],
            "base_digest": None,
            "signed_in_at": _SIGNED_IN_AT,
        }
    ]
    assert supervisor.calls == [("capture", "lease"), ("mark", login_digest(_OWN_FILE))]
    # A refresh is marked once kept.
    refreshed = {**_CHANGED, "base": login_digest(_KEPT_FILE), "signed_in_at": None}
    supervisor, control = _Supervisor(refreshed), _Control(True)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), supervisor, "lease")  # type: ignore[arg-type]
    assert control.given[0]["base_digest"] == login_digest(_KEPT_FILE)
    assert supervisor.calls == [("capture", "lease"), ("mark", login_digest(_OWN_FILE))]
    # Another chat's change came first: the marker stays as it was.
    supervisor, control = _Supervisor(refreshed), _Control(False)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), supervisor, "lease")  # type: ignore[arg-type]
    assert supervisor.calls == [("capture", "lease")]
    # Unchanged: nothing is sent.
    supervisor, control = _Supervisor({"changed": False}), _Control(True)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), supervisor, "lease")  # type: ignore[arg-type]
    assert control.given == []


class _MemberLogin:
    """The sandbox manager's half over the real login dir; a mark can be made to fail."""

    def __init__(self) -> None:
        self.fail_marks = False
        self.calls: list[tuple[str, Any]] = []

    def capture_kept_login(self, thread_id: str, *, token: str, timeout_s: float) -> dict[str, Any]:
        self.calls.append(("capture", token))
        copy = _take(_Sandbox())
        if copy is None:
            return {"changed": False}
        return {
            "changed": True,
            "content": encode_login(copy.data),
            "digest": copy.digest,
            "base": copy.base,
            "signed_in_at": copy.signed_in_at,
            "marker": copy.marker,
        }

    def mark_kept_login(
        self, thread_id: str, *, token: str, digest: str, over: str, timeout_s: float
    ) -> None:
        self.calls.append(("mark", digest))
        if self.fail_marks:
            raise SandboxError("the chat's kept sign-in could not be marked")
        mark_kept_login(_Sandbox(), SimpleNamespace(), digest=digest, over=over, **_MEMBER)  # type: ignore[arg-type]


class _Order(_Control):
    def __init__(self, kept: bool | Exception, member: _MemberLogin) -> None:
        super().__init__(kept)
        self.member = member

    def keep_subscription_login(self, **body: Any) -> bool:
        self.member.calls.append(("give", body["base_digest"]))
        return super().keep_subscription_login(**body)


def _marker(login) -> tuple[str, int]:
    marker = login / KEPT_LOGIN_MARKER
    return marker.read_text(), int(marker.stat().st_mtime)


def test_a_new_sign_in_is_marked_as_sent_before_it_is_given(login) -> None:
    _hold(login, _OWN_FILE, KEPT_LOGIN_NEW)
    member = _MemberLogin()
    seen: list[tuple[str, int]] = []

    class _Looks(_Order):
        def keep_subscription_login(self, **body: Any) -> bool:
            seen.append(_marker(login))
            return super().keep_subscription_login(**body)

    control = _Looks(True, member)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), member, "lease")  # type: ignore[arg-type]
    first = login_digest(_OWN_FILE)
    assert member.calls == [("capture", "lease"), ("give", None), ("mark", first)]
    # The marker keeps the time of the sign-in, which is sent with it.
    assert seen == [(_SENT, _SIGNED_IN_AT)]
    assert control.given[0]["signed_in_at"] == _SIGNED_IN_AT
    assert _marker(login)[0] == first


@pytest.mark.parametrize("marker", [KEPT_LOGIN_NEW, login_digest(_KEPT_FILE)])
@pytest.mark.parametrize("window", ["read", "upload"])
def test_a_sign_in_made_while_the_turns_end_gives_the_login_is_given_next(
    login, monkeypatch, window, marker
) -> None:
    """In the chat's Terminal, after the login was read or while it is uploaded."""
    _hold(login, _OWN_FILE, marker)
    newer = b'{"tokens": {"refresh_token": "signed-in-meanwhile"}}\n'

    def signs_in() -> None:
        _hold(login, newer, KEPT_LOGIN_NEW)

    member = _MemberLogin()

    class _Busy(_Order):
        def keep_subscription_login(self, **body: Any) -> bool:
            if window == "upload":
                signs_in()
            return super().keep_subscription_login(**body)

    read = host_kept.read_kept_login

    def reads(*args: Any, **options: Any) -> KeptLoginCopy | None:
        copy = read(*args, **options)
        if window == "read":
            signs_in()
        return copy

    with monkeypatch.context() as patched:
        patched.setattr(host_kept, "read_kept_login", reads)
        control = _Busy(True, member)
        _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), member, "lease")  # type: ignore[arg-type]
    assert _marker(login)[0] == KEPT_LOGIN_NEW
    # So a Forget made before it leaves it alone, and it goes as a sign-in, not as a refresh.
    given = _take(_Sandbox())
    assert given is not None
    assert (given.data, given.base) == (newer, None)
    assert given.signed_in_at is not None


@pytest.mark.parametrize(
    "answer", [True, httpx.ReadTimeout("answer lost")], ids=["kept", "answer-lost"]
)
def test_a_refresh_of_a_new_sign_in_is_based_on_it_whatever_became_of_its_answer(
    login, answer
) -> None:
    # The control plane took the new sign-in D1, and the chat's marker could
    # not be written once it answered (or its answer never came). The owner
    # then clicks Forget, and the CLI refreshes the login. The refresh must
    # name D1 as its base, which the tombstone refuses: sent with no base, it
    # would be stored over the Forget and reach the owner's other chats.
    _hold(login, _OWN_FILE, KEPT_LOGIN_NEW)
    member = _MemberLogin()
    member.fail_marks = True
    first = _Order(answer, member)
    _SharedLiveAttempt._give_kept_login(_turn(first, _kept()), member, "lease")  # type: ignore[arg-type]
    assert [given["base_digest"] for given in first.given] == [None]
    refreshed = b'{"tokens": {"refresh_token": "refreshed-token-0123456789abcdef"}}\n'
    (login / "auth.json").write_bytes(refreshed)
    member.calls.clear()
    control = _Order(False, member)
    forgotten = KeptLogin(runtime="codex", state="forgotten", previous=(login_digest(_OWN_FILE),))
    _SharedLiveAttempt._give_kept_login(_turn(control, forgotten), member, "lease")  # type: ignore[arg-type]
    assert [given["base_digest"] for given in control.given] == [login_digest(_OWN_FILE)]
    # Its next start drops it, as for any login a Forget left behind.
    assert _sync(_Sandbox(), forgotten) == "forget"


def _refused(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://control.test/subscription-login")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(f"{status}", request=request, response=response)


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("answer lost"),
        _refused(422),
        LeaseLost("gone"),
        False,
    ],
    ids=["not-sent", "answer-lost", "refused", "lease-lost", "not-kept"],
)
def test_a_new_sign_in_not_known_to_be_stored_is_given_again_as_the_same_one(
    login, failure
) -> None:
    """Whether it arrived is unknown here, and the control plane can tell: it knows its SHA-256."""
    _hold(login, _OWN_FILE, KEPT_LOGIN_NEW)
    member = _MemberLogin()
    attempt = _turn(_Order(failure, member), _kept())
    with pytest.raises(LeaseLost) if isinstance(failure, LeaseLost) else nullcontext():
        _SharedLiveAttempt._give_kept_login(attempt, member, "lease")  # type: ignore[arg-type]
    assert _marker(login) == (_SENT, _SIGNED_IN_AT)
    digest = login_digest(_OWN_FILE)
    again = KeptLoginCopy(_OWN_FILE, digest, base=digest, signed_in_at=_SIGNED_IN_AT)
    assert _take(_Sandbox()) == again


@pytest.mark.parametrize(
    ("kept", "action"),
    [
        # Nothing of it arrived, and the owner has not signed in or forgotten since: it stays.
        (_kept(signed_in_at=_SIGNED_IN_AT), None),
        (KeptLogin(runtime="codex", state="forgotten", signed_in_at=_SIGNED_IN_AT), None),
        # The owner signed in elsewhere after it, or forgot.
        (_kept(signed_in_at=_SIGNED_IN_AT + 1), "restore"),
        (KeptLogin(runtime="codex", state="forgotten", signed_in_at=_SIGNED_IN_AT + 1), "forget"),
        # It had arrived, and a refresh or a new sign-in has replaced it, or a Forget.
        (_kept(previous=(login_digest(_OWN_FILE),)), "restore"),
        (
            KeptLogin(runtime="codex", state="forgotten", previous=(login_digest(_OWN_FILE),)),
            "forget",
        ),
        # It had arrived and is the kept one.
        (_kept(_OWN_FILE), "mark"),
        # Keeping is off: it may have been stored.
        (KeptLogin(runtime="codex", state="off"), "forget"),
    ],
)
@pytest.mark.parametrize("refreshed", [False, True])
def test_a_sign_in_whose_upload_failed_gives_way_only_to_a_later_one(
    login, kept, action, refreshed
) -> None:
    _hold(login, b'{"refreshed": 1}' if refreshed else _OWN_FILE, _SENT)
    if refreshed and action == "mark":
        action = None  # A refresh of the kept one, not given yet.
    assert _sync(_Sandbox(), kept) == action


def test_a_new_sign_in_that_could_not_be_marked_is_not_given(login, monkeypatch) -> None:
    _hold(login, _OWN_FILE, KEPT_LOGIN_NEW)
    monkeypatch.setattr(host_kept, "_TAKE_NEW", "exit 1")
    member = _MemberLogin()
    control = _Order(True, member)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), member, "lease")  # type: ignore[arg-type]
    assert control.given == []
    assert _marker(login) == (KEPT_LOGIN_NEW, _SIGNED_IN_AT)


def test_a_deployment_that_keeps_nothing_never_reads_the_chats_login() -> None:
    supervisor, control = _Supervisor(_CHANGED), _Control(True)
    _SharedLiveAttempt._give_kept_login(_turn(control), supervisor, "lease")  # type: ignore[arg-type]
    assert supervisor.calls == [] and control.given == []
    # Keeping off: the claim says so, and nothing is read or given either.
    off = KeptLogin(runtime="codex", state="off")
    _SharedLiveAttempt._give_kept_login(_turn(control, off), supervisor, "lease")  # type: ignore[arg-type]
    assert supervisor.calls == [] and control.given == []


def test_only_a_lost_lease_ends_a_turn_whose_login_was_not_given(caplog) -> None:
    caplog.set_level(logging.INFO)
    for supervisor, control in (
        (_Supervisor(_CHANGED, fail=SandboxError(f"the file {_OWN_FILE!r}")), _Control(True)),
        (_Supervisor(_CHANGED), _Control(httpx.ConnectError(f"refused {_OWN_FILE!r}"))),
    ):
        _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), supervisor, "lease")  # type: ignore[arg-type]
    failures = [r for r in caplog.records if getattr(r, "event", "") == "kept_login_not_given"]
    assert [record.error_type for record in failures] == ["SandboxError", "ConnectError"]
    # Only the error's type is logged, never what it says.
    for record in caplog.records:
        assert "refresh-token" not in repr(vars(record))
    with pytest.raises(LeaseLost):
        _SharedLiveAttempt._give_kept_login(
            _turn(_Control(LeaseLost("gone")), _kept()),  # type: ignore[arg-type]
            _Supervisor(_CHANGED),
            "lease",
        )


class _State:
    def __init__(self, member: SimpleNamespace) -> None:
        self.lock = nullcontext()
        self.member = member
        self.tokens: list[str] = []

    def leased_member(self, thread_id: str, token: str):
        self.tokens.append(token)
        return SimpleNamespace(spec="the group's spec"), self.member


def _sessions(member: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        _state=_State(member),
        _manager=SimpleNamespace(backend=SimpleNamespace(gid=10001)),
    )


def _launch(**changes: Any) -> ResidentLaunch:
    return resident_launch(
        _THREAD, SharedResidentLaunchConfig(**_subscription(slot_id=2, **changes))
    )


def test_the_supervisor_copies_a_leased_members_login_only_between_turns(monkeypatch) -> None:
    steps: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        member_sign_ins,
        "take_kept_login",
        lambda manager, spec, **who: steps.append(("read", {"spec": spec, **who})),
    )
    monkeypatch.setattr(
        member_sign_ins, "mark_kept_login", lambda manager, spec, **who: steps.append(("mark", who))
    )
    member = SimpleNamespace(current_turn=None, transport=SimpleNamespace(launch=_launch()))
    sessions = _sessions(member)
    member_sessions.MemberSessions.kept_login(sessions, _THREAD, "lease")  # type: ignore[arg-type]
    member_sessions.MemberSessions.kept_login(
        sessions, _THREAD, "lease", mark="a" * 64, over="b" * 64
    )  # type: ignore[arg-type]
    assert sessions._state.tokens == ["lease", "lease"]
    who = {"slot_id": 2, "thread_id": _THREAD, "user_uid": MEMBER_UID_BASE + 2, "user_gid": 10001}
    assert steps == [
        ("read", {"spec": "the group's spec", "runtime_id": "codex", **who}),
        ("mark", {"digest": "a" * 64, "over": "b" * 64, **who}),
    ]
    member.current_turn = object()
    with pytest.raises(SessionBusy):
        member_sessions.MemberSessions.kept_login(sessions, _THREAD, "lease")  # type: ignore[arg-type]
    keyed = SimpleNamespace(
        current_turn=None,
        transport=SimpleNamespace(launch=SimpleNamespace(inference_subscription="")),
    )
    with pytest.raises(SandboxError):
        member_sessions.MemberSessions.kept_login(_sessions(keyed), _THREAD, "lease")  # type: ignore[arg-type]


def _new_sign_in(login, *, slot_id: int = 2) -> KeptLoginCopy | None:
    """The control plane's take of a new sign-in: no lease, the member's own slot."""
    sandbox = _Sandbox()
    sandbox.backend = SimpleNamespace(gid=10001)  # type: ignore[attr-defined]
    group = SimpleNamespace(spec="the group's spec")
    member = SimpleNamespace(resident_slot_id=2, login_lock=threading.Lock())
    state = SimpleNamespace(lock=nullcontext(), member=lambda thread_id: (group, member))
    return take_new_sign_in(
        state,  # type: ignore[arg-type]
        sandbox,  # type: ignore[arg-type]
        _THREAD,
        runtime_id="codex",
        slot_id=slot_id,
    )


def test_a_terminal_sign_in_is_taken_at_once_and_only_a_new_one(login) -> None:
    digest = login_digest(_OWN_FILE)
    assert _new_sign_in(login) is None
    # The chat's own login, made where nothing was kept: never read.
    _hold(login, _OWN_FILE, None)
    assert _new_sign_in(login) is None
    # A refresh of a kept one is only ever given at the end of a turn.
    (login / KEPT_LOGIN_MARKER).write_text(login_digest(_KEPT_FILE))
    assert _new_sign_in(login) is None
    # A new sign-in is marked with its SHA-256 as it is taken, before it is stored.
    (login / KEPT_LOGIN_MARKER).write_text(KEPT_LOGIN_NEW)
    os.utime(login / KEPT_LOGIN_MARKER, (_SIGNED_IN_AT, _SIGNED_IN_AT))
    assert _new_sign_in(login) == KeptLoginCopy(_OWN_FILE, digest, None, _SIGNED_IN_AT)
    assert _marker(login) == (_SENT, _SIGNED_IN_AT)
    # Taken already: nothing new to take.
    assert _new_sign_in(login) is None
    # The chat's agent moved to another slot since: its sign-in is not there.
    (login / KEPT_LOGIN_MARKER).write_text(KEPT_LOGIN_NEW)
    with pytest.raises(SandboxError):
        _new_sign_in(login, slot_id=3)


def test_a_sign_in_that_changes_as_it_is_taken_is_left_new(login, monkeypatch) -> None:
    _hold(login, _OWN_FILE, KEPT_LOGIN_NEW)
    read = host_kept.read_kept_login

    def refreshed_meanwhile(*args: Any, **kwargs: Any) -> KeptLoginCopy | None:
        copy = read(*args, **kwargs)
        (login / "auth.json").write_bytes(_KEPT_FILE)
        return copy

    monkeypatch.setattr(host_kept, "read_kept_login", refreshed_meanwhile)
    assert _new_sign_in(login) is None
    assert (login / KEPT_LOGIN_MARKER).read_text() == KEPT_LOGIN_NEW


def test_a_sign_in_larger_than_a_login_is_never_hashed_to_be_marked(login) -> None:
    big = b"x" * (KEPT_LOGIN_MAX_BYTES + 1)
    _hold(login, big, KEPT_LOGIN_NEW)
    sandbox = _Sandbox()
    result = host_kept._step(
        sandbox,  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        host_kept._TAKE_NEW,
        [str(login), "auth.json", KEPT_LOGIN_MARKER, login_digest(big), str(KEPT_LOGIN_MAX_BYTES)],
        user_uid=0,
        user_gid=0,
    )
    assert result.returncode == host_kept._CHANGED
    assert (login / KEPT_LOGIN_MARKER).read_text() == KEPT_LOGIN_NEW
