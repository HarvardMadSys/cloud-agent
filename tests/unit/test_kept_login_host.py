"""The host's half of an owner's sign-in kept across their chats.

The steps run their real scripts here, against a login dir under the test's
own temporary directory, as a sandbox runs them as the chat's member: the
file crosses on stdin and stdout only, and a link where the login or its
directory should be is replaced, never followed.
"""

from __future__ import annotations

import json
import logging
import stat
import subprocess
from contextlib import nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.claims import CLAIM_DEFAULTS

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
)
from cloud_agent_host.resident_launch_config import SharedResidentLaunchConfig, resident_launch
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.subscription_sign_in import (
    _MARK_AFTER,
    SubscriptionSignInRequired,
    require_signed_in,
)
from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt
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
    from cloud_agent_host.resident_transport import ResidentLaunch

_THREAD = "athr_1"
_MEMBER = {"slot_id": 2, "thread_id": _THREAD, "user_uid": 11003, "user_gid": 10001}
_KEPT_FILE = b'{"tokens": {"refresh_token": "kept-refresh-token-0123456789abcdef"}}\n'
_OWN_FILE = b'{"tokens": {"refresh_token": "own-refresh-token-0123456789abcdef"}}\n'


def _kept(data: bytes = _KEPT_FILE, runtime: str = "codex") -> KeptLogin:
    return KeptLogin(
        runtime=runtime, state="kept", content=encode_login(data), digest=login_digest(data)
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


def _hold(login, data: bytes, marker: str | None, name: str = "auth.json") -> None:
    (login / name).parent.mkdir(parents=True, exist_ok=True)
    (login / name).write_bytes(data)
    if marker is not None:
        (login / KEPT_LOGIN_MARKER).write_text(marker)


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
    _hold(login, _OWN_FILE, login_digest(_OWN_FILE))
    assert _sync(_Sandbox(), _kept()) == "restore"
    assert (login / "auth.json").read_bytes() == _KEPT_FILE


def test_a_chat_already_holding_the_kept_one_is_only_marked(login) -> None:
    _hold(login, _KEPT_FILE, None)
    assert _sync(_Sandbox(), _kept()) == "mark"
    assert (login / KEPT_LOGIN_MARKER).read_text() == login_digest(_KEPT_FILE)


def test_a_forgotten_sign_in_goes_with_its_marker_and_a_later_one_stays(login) -> None:
    forgotten = KeptLogin(runtime="codex", state="forgotten")
    _hold(login, _OWN_FILE, login_digest(_KEPT_FILE))
    assert _sync(_Sandbox(), forgotten) == "forget"
    assert list(login.iterdir()) == []
    # The owner signed in here since, to keep it, or as the chat's own: it stays.
    for marker in (KEPT_LOGIN_NEW, None):
        _hold(login, _OWN_FILE, marker)
        assert _sync(_Sandbox(), forgotten) is None
        assert (login / "auth.json").read_bytes() == _OWN_FILE


def test_with_keeping_off_a_chat_drops_a_kept_copy_and_keeps_the_rest(login) -> None:
    off = KeptLogin(runtime="codex", state="off")
    _hold(login, _KEPT_FILE, login_digest(_KEPT_FILE))
    assert _sync(_Sandbox(), off) == "forget"
    assert list(login.iterdir()) == []
    # A sign-in made here, to keep or as the chat's own, stays.
    for marker in (KEPT_LOGIN_NEW, None):
        _hold(login, _OWN_FILE, marker)
        assert _sync(_Sandbox(), off) is None
        assert (login / "auth.json").read_bytes() == _OWN_FILE


def test_with_nothing_kept_a_login_that_was_kept_is_kept_again(login) -> None:
    nothing = KeptLogin(runtime="codex", state="none")
    _hold(login, _OWN_FILE, login_digest(_OWN_FILE))
    assert _sync(_Sandbox(), nothing) == "renew"
    assert (login / KEPT_LOGIN_MARKER).read_text() == KEPT_LOGIN_NEW
    assert _read(_Sandbox()) == KeptLoginCopy(
        data=_OWN_FILE, digest=login_digest(_OWN_FILE), base=None
    )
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


def test_the_end_of_a_turn_copies_out_only_a_new_sign_in_or_a_refresh(login) -> None:
    assert _read(_Sandbox()) is None
    # The chat's own login, made where nothing was kept: never read.
    _hold(login, _OWN_FILE, None)
    own = _Sandbox()
    assert _read(own) is None
    assert own.calls and not any(_OWN_FILE.decode() in str(call) for call in own.calls)
    # The owner signed in here to keep it: no base.
    (login / KEPT_LOGIN_MARKER).write_text(KEPT_LOGIN_NEW)
    copy = _read(_Sandbox())
    assert copy == KeptLoginCopy(data=_OWN_FILE, digest=login_digest(_OWN_FILE), base=None)
    assert _OWN_FILE.decode() not in repr(copy)
    # Unchanged since the chat took or gave it: nothing to send.
    (login / KEPT_LOGIN_MARKER).write_text(login_digest(_OWN_FILE))
    assert _read(_Sandbox()) is None
    # A refresh of the kept one: based on it.
    (login / KEPT_LOGIN_MARKER).write_text(login_digest(_KEPT_FILE))
    assert _read(_Sandbox()).base == login_digest(_KEPT_FILE)
    # A marker that is neither a digest nor a new sign-in's is no marker.
    for marker in ("garbage\n" + "a" * 64, "a" * 63, "NEW", "news", ""):
        (login / KEPT_LOGIN_MARKER).write_text(marker)
        assert _read(_Sandbox()) is None, marker


def test_a_file_its_cli_is_rewriting_is_not_copied_out(login) -> None:
    # Cut short, or emptied, as the CLI rewrites it in place: the next turn's end reads it again.
    for torn in (_OWN_FILE[: len(_OWN_FILE) // 2], b" ", b"{}"):
        _hold(login, torn, KEPT_LOGIN_NEW)
        assert _read(_Sandbox()) is None, torn
    _hold(login, _OWN_FILE, KEPT_LOGIN_NEW)
    assert _read(_Sandbox()) == KeptLoginCopy(
        data=_OWN_FILE, digest=login_digest(_OWN_FILE), base=None
    )


def test_a_file_larger_than_a_login_is_never_copied_out(login) -> None:
    _hold(login, b"x" * (KEPT_LOGIN_MAX_BYTES + 1), KEPT_LOGIN_NEW)
    assert _read(_Sandbox()) is None


def test_marking_records_what_the_control_plane_kept(login) -> None:
    digest = login_digest(_OWN_FILE)
    # A chat with no login dir has nothing to mark.
    mark_kept_login(_Sandbox(), SimpleNamespace(), digest=digest, **_MEMBER)  # type: ignore[arg-type]
    assert not login.exists()
    _hold(login, _OWN_FILE, None)
    mark_kept_login(_Sandbox(), SimpleNamespace(), digest=digest, **_MEMBER)  # type: ignore[arg-type]
    assert (login / KEPT_LOGIN_MARKER).read_text() == digest
    with pytest.raises(ValueError):
        mark_kept_login(_Sandbox(), SimpleNamespace(), digest="../x", **_MEMBER)  # type: ignore[arg-type]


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
        ("false", "", 1, "a" * 64),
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
        _THREAD, SharedResidentLaunchConfig(**_subscription(kept_login=_kept()))
    )
    client = SandboxManagerClient.__new__(SandboxManagerClient)
    sent: dict[str, Any] = {}

    def request(method, thread_id, suffix="", *, payload=None, timeout=None):
        sent.update(payload)
        return {}

    client._shared_request = request  # type: ignore[method-assign]
    client.ensure_shared_resident(_THREAD, token="lease", launch=launch)
    wire = json.loads(json.dumps(sent["launch"]))
    assert wire["kept_login"] == _kept().model_dump(mode="json")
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
    assert control.keep_subscription_login(runtime="codex", content=copy, base_digest=None)
    assert not control.keep_subscription_login(runtime="codex", content=copy, base_digest="a" * 64)
    with pytest.raises(LeaseLost):
        control.keep_subscription_login(runtime="codex", content=copy, base_digest=None)
    assert seen[0] == {
        "path": "/v1/agent/worker/jobs/ajob_1/subscription-login",
        "runtime": "codex",
        "content": copy,
        "base_digest": None,
    }


class _Supervisor:
    def __init__(self, copy: dict[str, Any], *, fail: Exception | None = None) -> None:
        self.copy = copy
        self.fail = fail
        self.calls: list[tuple[str, Any]] = []

    def capture_kept_login(self, thread_id: str, *, token: str) -> dict[str, Any]:
        self.calls.append(("capture", token))
        if self.fail is not None:
            raise self.fail
        return self.copy

    def mark_kept_login(self, thread_id: str, *, token: str, digest: str) -> None:
        self.calls.append(("mark", digest))


class _Control:
    def __init__(self, kept: bool | Exception) -> None:
        self.kept = kept
        self.given: list[dict[str, Any]] = []

    def keep_subscription_login(self, **body: Any) -> bool:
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
    return SimpleNamespace(job=job, control=control)


_CHANGED = {
    "changed": True,
    "content": encode_login(_OWN_FILE),
    "digest": login_digest(_OWN_FILE),
    "base": None,
}


def test_the_end_of_a_turn_gives_a_changed_login_and_marks_it_once_kept() -> None:
    supervisor, control = _Supervisor(_CHANGED), _Control(True)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), supervisor, "lease")  # type: ignore[arg-type]
    assert control.given == [
        {"runtime": "codex", "content": _CHANGED["content"], "base_digest": None}
    ]
    assert supervisor.calls == [("capture", "lease"), ("mark", login_digest(_OWN_FILE))]
    # Another chat's change came first: the marker stays as it was.
    supervisor, control = _Supervisor(_CHANGED), _Control(False)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), supervisor, "lease")  # type: ignore[arg-type]
    assert supervisor.calls == [("capture", "lease")]
    # Unchanged: nothing is sent.
    supervisor, control = _Supervisor({"changed": False}), _Control(True)
    _SharedLiveAttempt._give_kept_login(_turn(control, _kept()), supervisor, "lease")  # type: ignore[arg-type]
    assert control.given == []


def test_a_deployment_that_keeps_nothing_never_reads_the_chats_login() -> None:
    supervisor, control = _Supervisor(_CHANGED), _Control(True)
    _SharedLiveAttempt._give_kept_login(_turn(control), supervisor, "lease")  # type: ignore[arg-type]
    assert supervisor.calls == [] and control.given == []
    # Keeping off: the claim says so, and nothing is read or given either.
    off = KeptLogin(runtime="codex", state="off")
    _SharedLiveAttempt._give_kept_login(_turn(control, off), supervisor, "lease")  # type: ignore[arg-type]
    assert supervisor.calls == [] and control.given == []


def test_a_kept_sign_in_this_host_cannot_read_leaves_the_turn_on_its_chats_own(caplog) -> None:
    body = {
        **CLAIM_DEFAULTS,
        "job_id": "ajob_1",
        "thread_id": _THREAD,
        "attempt_id": 7,
        "attempt_no": 1,
        "repo": "o/n",
        "base_sha": "a" * 40,
        "task_prompt": "do it",
        "runtime": "codex",
        "model": "gpt-6.2-sol",
        "worker_token": "ajt.a.b",
    }
    kept = _kept()
    claimed = ClaimedJob.from_response({**body, "kept_login": kept.model_dump(mode="json")})
    assert claimed.kept_login == kept
    caplog.set_level(logging.WARNING)
    # A newer control plane's: an agent this host keeps nothing of, a state it
    # does not know, or a file that is not what it says.
    for unread in (
        {"runtime": "future-agent", "state": "none"},
        {"runtime": "codex", "state": "paused"},
        {**kept.model_dump(mode="json"), "digest": "0" * 64},
    ):
        assert ClaimedJob.from_response({**body, "kept_login": unread}).kept_login is None
    events = [getattr(record, "event", None) for record in caplog.records]
    assert events.count("kept_login_not_understood") == 3
    # Never the owner's credential in the log.
    assert kept.content not in caplog.text and "kept-refresh-token" not in caplog.text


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
        member_sessions,
        "read_kept_login",
        lambda manager, spec, **who: steps.append(("read", {"spec": spec, **who})),
    )
    monkeypatch.setattr(
        member_sessions, "mark_kept_login", lambda manager, spec, **who: steps.append(("mark", who))
    )
    member = SimpleNamespace(current_turn=None, transport=SimpleNamespace(launch=_launch()))
    sessions = _sessions(member)
    member_sessions.MemberSessions.kept_login(sessions, _THREAD, "lease")  # type: ignore[arg-type]
    member_sessions.MemberSessions.kept_login(sessions, _THREAD, "lease", mark="a" * 64)  # type: ignore[arg-type]
    assert sessions._state.tokens == ["lease", "lease"]
    who = {"slot_id": 2, "thread_id": _THREAD, "user_uid": MEMBER_UID_BASE + 2, "user_gid": 10001}
    assert steps == [
        ("read", {"spec": "the group's spec", "runtime_id": "codex", **who}),
        ("mark", {"digest": "a" * 64, **who}),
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
