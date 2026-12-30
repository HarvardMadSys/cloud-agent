"""A turn whose agent its owner has not signed in to waits, then goes on by itself."""

from __future__ import annotations

import json
import subprocess
import threading
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from tests.support.archive_policy import hooked_supervisor
from tests.support.claims import CLAIM_DEFAULTS
from tests.support.process_backend import ProcessBackend
from tests.support.sandbox_manager_stand_ins import RecordingTerminalProcess
from tests.support.supervisor_stand_ins import (
    StandInManager,
    StandInTransport,
    StandInTransportFactory,
)
from tests.unit.test_agent_runner import _JOB, _run_shared_boundary_case

from cloud_agent_host import control_plane_client, kept_logins
from cloud_agent_host.claimed_job import ClaimedJob
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.kept_logins import sync_kept_login
from cloud_agent_host.manager_api.context import supervisor_error
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_host.service import attempt_lease
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired, required_vendor
from cloud_agent_host.supervisor import member_sign_ins
from cloud_agent_host.supervisor.member_sign_ins import take_new_sign_in
from cloud_agent_host.turn import shared_live_attempt, sign_in_wait
from cloud_agent_shared.contract.manager_members import ACTIVATION_UNKNOWN
from cloud_agent_shared.contract.manager_start import SIGN_IN_REQUIRED, SignInNeeded
from cloud_agent_shared.kept_logins import (
    KEPT_LOGIN_MARKER,
    KEPT_LOGIN_NEW,
    KeptLogin,
    encode_login,
    kept_login_action,
    login_digest,
)
from cloud_agent_shared.model_connections import ModelConnectionAccess

_THREAD = _JOB.thread_id
_REFUSAL = str(SubscriptionSignInRequired(required_vendor("codex"), kept=True))
_KEPT = KeptLogin(
    runtime="codex",
    state="kept",
    content=encode_login(b'{"tokens":"the older one"}'),
    digest=login_digest(b'{"tokens":"the older one"}'),
)
_ON_A_PLAN = {
    "model": "gpt-6.2-sol",
    "kept_login": _KEPT,
    "model_connection": ModelConnectionAccess(
        connection_id="sub_codex",
        revision=1,
        base_url="https://chatgpt.com",
        protocol="responses",
        subscription=True,
    ),
    "waits_for_sign_in": True,
}


def _refused(finished: int) -> SandboxManagerError:
    return SandboxManagerError(
        503,
        _REFUSAL,
        owner_readable=True,
        refusal=SIGN_IN_REQUIRED,
        facts=SignInNeeded(sign_ins=finished),
    )


class _Host:
    """The sandbox manager a waiting turn asks: refuses starts, and answers its polls."""

    def __init__(self, monkeypatch, *, refusals: int = 1) -> None:
        self.now = 0.0
        self.sign_ins = 0
        self.stopped = False
        #: Starts refused whatever the sign-ins say.
        self.refusals = refusals
        self.refuse = _refused
        self.starts: list[tuple[float, Any]] = []
        self.polls: list[float] = []
        #: What happens at which time, in order.
        self.plan: list[tuple[float, Any]] = []
        self.answers: list[Exception] = []
        self.heart = SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=90)
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)
        for module in (shared_live_attempt, sign_in_wait, attempt_lease, control_plane_client):
            monkeypatch.setattr(module, "time", clock)
        monkeypatch.setattr(shared_live_attempt, "require_residency_connection", lambda *_: None)

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        while self.plan and self.plan[0][0] <= self.now:
            self.plan.pop(0)[1]()

    def signs_in(self) -> None:
        self.sign_ins += 1

    def poll(self, _thread_id: str, *, token: str) -> dict[str, Any]:
        assert token == "lease"
        self.polls.append(self.now)
        if self.answers:
            raise self.answers.pop(0)
        return {"sign_ins": self.sign_ins, "stopped": self.stopped}

    def configure(self, control: Any, supervisor: Any, _finish: Any) -> None:
        self.control = control
        answer, lease = (
            supervisor.ensure_shared_resident.side_effect,
            supervisor.acquire_shared.side_effect,
        )

        def ensure(*args: Any, launch: Any, **kwargs: Any) -> dict[str, Any]:
            self.starts.append((self.now, launch))
            if self.refusals:
                self.refusals -= 1
                raise self.refuse(self.sign_ins)
            return answer(*args, launch=launch, **kwargs)

        supervisor.acquire_shared.side_effect = lambda *a, **k: {
            **lease(*a, **k),
            "resident_state": "stopped",
        }
        supervisor.ensure_shared_resident.side_effect = ensure
        supervisor.sign_in_wait.side_effect = self.poll
        control.heartbeat.side_effect = lambda _ttl: {"cancel_requested": self.stopped}
        control.establish_shared_residency.side_effect = [
            {"generation": generation, "credential": ""} for generation in range(11, 20)
        ]

    def run(self, monkeypatch, **job: Any) -> tuple[int, Any, Any]:
        result, control, _supervisor, finish = _run_shared_boundary_case(
            monkeypatch,
            0,
            None,
            "codex",
            configure=self.configure,
            heart=self.heart,
            job_changes=_ON_A_PLAN | job,
        )
        return result, control, finish

    def told_the_control_plane(self) -> list[dict[str, Any]]:
        """What the host said of its turn beside the log."""
        calls = self.control.append_event.call_args_list
        return [call.kwargs["news"] for call in calls if call.kwargs.get("news")]

    def phases(self) -> list[dict[str, Any]]:
        events = [call.args[0] for call in self.control.append_event.call_args_list]
        return [
            dict(event.payload)
            for event in events
            if event.event_type == "lifecycle"
            and str(event.payload["phase"]).startswith("subscription_")
        ]


def test_the_turn_goes_on_by_itself_once_its_owner_signed_in(monkeypatch) -> None:
    host = _Host(monkeypatch)
    host.plan = [(240.0, host.signs_in)]

    result, control, finish = host.run(monkeypatch)

    assert result == 0
    assert finish.call_args.args[0] == "succeeded"
    # One start before the wait and one after it: the CLI is never started to find out.
    assert [round(at) for at, _launch in host.starts] == [0, 240]
    assert 200 < len(host.polls) < 250
    waiting, signed_in = host.phases()
    assert waiting.pop("phase") == "subscription_sign_in_waiting"
    expires_at = datetime.fromisoformat(waiting.pop("expires_at"))
    assert expires_at.utcoffset() == timedelta(0)
    assert waiting == {"runtime": "codex"}
    assert signed_in == {"phase": "subscription_signed_in", "runtime": "codex"}
    assert host.told_the_control_plane() == [
        {"waiting_for_sign_in": True},
        {"waiting_for_sign_in": False},
    ]
    # The same attempt and the same prompt: nothing is given back or admitted twice.
    control.admit_chat_turn.assert_called_once()
    assert control.admit_chat_turn.call_args.kwargs["residency_generation"] == 12
    control.release_turn.assert_not_called()


def test_a_turn_already_signed_in_does_not_wait(monkeypatch) -> None:
    """A sign-in of an earlier turn, still in this sandbox."""
    host = _Host(monkeypatch, refusals=0)
    host.sign_ins = 1
    result, _control, _finish = host.run(monkeypatch)
    assert result == 0
    assert host.polls == []
    assert host.phases() == []


def test_a_sign_in_that_ends_while_the_cli_is_refused_is_not_missed(monkeypatch) -> None:
    host = _Host(monkeypatch)
    configure = host.configure

    def refuse_as_the_login_ends(control: Any, supervisor: Any, finish: Any) -> None:
        configure(control, supervisor, finish)
        ensure = supervisor.ensure_shared_resident.side_effect

        def ends_meanwhile(*args: Any, **kwargs: Any) -> dict[str, Any]:
            try:
                return ensure(*args, **kwargs)
            except SandboxManagerError:
                # After the refusal read the count, before the runner has its answer.
                host.signs_in()
                raise

        supervisor.ensure_shared_resident.side_effect = ends_meanwhile

    host.configure = refuse_as_the_login_ends  # type: ignore[method-assign]
    result, _control, finish = host.run(monkeypatch)
    assert result == 0
    assert finish.call_args.args[0] == "succeeded"
    assert host.polls == [0.0]


def test_a_wait_that_runs_out_fails_as_a_missing_sign_in_did(monkeypatch) -> None:
    host = _Host(monkeypatch)
    result, control, finish = host.run(monkeypatch)
    assert result == 2
    assert host.now == pytest.approx(sign_in_wait.SIGN_IN_WAIT_S) == 900
    finish.assert_called_once_with("failed", _REFUSAL)
    assert _REFUSAL.endswith("(subscription_sign_in_required)")
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    assert len(host.starts) == 1
    assert [phase["phase"] for phase in host.phases()] == ["subscription_sign_in_waiting"]


def test_a_control_plane_that_does_not_show_the_wait_has_the_turn_fail_at_once(monkeypatch) -> None:
    """Its owner would see a running turn for 15 minutes, and no sign-in."""
    host = _Host(monkeypatch)
    result, _control, finish = host.run(monkeypatch, waits_for_sign_in=False)
    assert result == 2
    assert host.now == 0
    assert host.polls == []
    assert host.phases() == []
    finish.assert_called_once_with("failed", _REFUSAL)


@pytest.mark.parametrize(("said", "waits"), [({}, False), ({"waits_for_sign_in": True}, True)])
def test_a_claim_of_an_earlier_release_does_not_ask_for_the_wait(said, waits) -> None:
    claim = {
        **CLAIM_DEFAULTS,
        "job_id": "ajob_1",
        "thread_id": "athr_1",
        "attempt_id": 1,
        "attempt_no": 1,
        "repo": "owner/name",
        "task_prompt": "hi",
        "runtime": "codex",
        "model": "m",
        "worker_token": "w",
    }
    assert ClaimedJob.from_response({**claim, **said}).waits_for_sign_in is waits


def test_a_sign_in_the_cli_does_not_accept_is_waited_for_again_in_the_same_time(
    monkeypatch,
) -> None:
    host = _Host(monkeypatch, refusals=99)
    host.plan = [(300.0, host.signs_in), (600.0, host.signs_in)]
    result, _control, finish = host.run(monkeypatch)
    assert result == 2
    finish.assert_called_once_with("failed", _REFUSAL)
    # One start for each sign-in: a refusal alone starts nothing.
    assert [round(at) for at, _launch in host.starts] == [0, 300, 600]
    assert host.now == pytest.approx(900)
    waits = [phase for phase in host.phases() if phase["phase"].endswith("_waiting")]
    assert len(waits) == 3
    assert len({phase["expires_at"] for phase in waits}) == 1


@pytest.mark.parametrize("told_by", ["heartbeat", "sandbox manager"])
def test_a_stop_ends_the_wait_at_once(monkeypatch, told_by) -> None:
    host = _Host(monkeypatch)

    def stop() -> None:
        if told_by == "heartbeat":
            host.heart.cancel_requested = True
        else:
            host.stopped = True

    host.plan = [(60.05, stop)]
    result, control, finish = host.run(monkeypatch)
    assert result == 0
    # The runner's own heartbeat may be 30 s away.
    assert host.now < 60.05 + 1.2
    assert finish.call_args.args[:2] == ("cancelled", "cancelled by owner")
    control.admit_chat_turn.assert_not_called()
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    assert len(host.starts) == 1


def test_a_lost_lease_ends_the_wait_at_once(monkeypatch) -> None:
    host = _Host(monkeypatch)
    host.plan = [(60.0, lambda: setattr(host.heart, "lease_lost", True))]
    result, _control, finish = host.run(monkeypatch)
    assert result == 3
    assert host.now < 60.3
    finish.assert_not_called()


def test_a_sandbox_manager_that_does_not_answer_is_asked_again(monkeypatch) -> None:
    host = _Host(monkeypatch)
    host.answers = [SandboxManagerError(503, "sandbox manager is unavailable")] * 5
    host.plan = [(20.0, host.signs_in)]
    result, _control, finish = host.run(monkeypatch)
    assert result == 0
    assert finish.call_args.args[0] == "succeeded"


def test_a_restarted_sandbox_manager_sends_the_turn_back_to_the_queue(monkeypatch) -> None:
    """It knows neither the lease nor the count, so the next attempt starts over."""
    host = _Host(monkeypatch)
    host.answers = [
        SandboxManagerError(503, "sandbox manager is unavailable"),
        SandboxManagerError(
            409, "shared member activation lease is stale", conflict="activation_unknown"
        ),
    ]
    result, control, finish = host.run(monkeypatch)
    assert result == 0
    control.release_turn.assert_called_once_with("sandbox_busy")
    finish.assert_not_called()


def test_a_refusal_for_any_other_reason_is_not_waited_for(monkeypatch) -> None:
    host = _Host(monkeypatch)
    host.refuse = lambda _finished: SandboxManagerError(503, "codex would not start")
    result, _control, finish = host.run(monkeypatch)
    assert result == 2
    assert finish.call_args.args[0] == "failed"
    assert host.polls == []
    assert host.phases() == []


# ── the kept sign-in the claim brought ─────────────────────────────────────


@pytest.mark.parametrize("state", ["kept", "none", "forgotten", "off"])
@pytest.mark.parametrize("taken", [False, True], ids=["before", "after"])
def test_the_new_sign_in_survives_the_kept_one_of_the_claim(
    monkeypatch, tmp_path, state, taken
) -> None:
    """The page gives the sign-in away as the turn goes on: before the start reads it, or after."""
    monkeypatch.setitem(
        _ON_A_PLAN,
        "kept_login",
        _KEPT if state == "kept" else KeptLogin(runtime="codex", state=state),
    )
    host = _Host(monkeypatch)
    host.plan = [(5.0, host.signs_in)]
    host.run(monkeypatch)
    first, second = (launch.kept_login for _at, launch in host.starts)
    assert first is _ON_A_PLAN["kept_login"]
    # The later start brings no kept sign-in, and still knows that the deployment keeps one.
    assert {launch.keeps_sign_in for _at, launch in host.starts} == {state != "off"}

    new = b'{"tokens":"just made"}'
    login = tmp_path / "logins"
    login.mkdir()
    (login / "auth.json").write_bytes(new)
    marker = login_digest(new) if taken else KEPT_LOGIN_NEW
    (login / KEPT_LOGIN_MARKER).write_text(marker)
    monkeypatch.setattr(kept_logins, "member_login_dir", lambda *_: str(login))
    if second is not None:
        # What the start would do with the claim's copy: replace or remove the one just made.
        sync_kept_login(
            _LocalSandbox(),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            second,
            slot_id=0,
            thread_id=_THREAD,
            user_uid=1,
            user_gid=1,
        )
    assert (login / "auth.json").read_bytes() == new
    assert (login / KEPT_LOGIN_MARKER).read_text() == marker


def test_the_claims_own_state_would_not_always_have_spared_it() -> None:
    """Why the second start carries none: a claim made before it may say to drop the chat's login."""
    new = login_digest(b'{"tokens":"just made"}')
    assert kept_login_action(_KEPT, new, new) is None
    assert kept_login_action(KeptLogin(runtime="codex", state="off"), new, new) == "forget"


class _LocalSandbox:
    """Runs a member's step here."""

    backend = SimpleNamespace(gid=10001)

    def exec_capture(self, _spec: Any, argv: list[str], **options: Any) -> Any:
        return subprocess.run(
            argv,
            input=options.get("input_bytes"),
            capture_output=True,
            check=False,
            timeout=options["timeout_s"],
        )


def _starting(state: Any, member: Any) -> Any:
    """The CLI's own start, which borrows no live process."""
    return member_sign_ins.starting_cli(
        state, SimpleNamespace(), member, SimpleNamespace(kept_login=None), borrow_only=False
    )


def test_the_clis_start_waits_for_a_sign_in_being_copied_out(monkeypatch, tmp_path) -> None:
    """A start ends every process of the member, the copy's own steps included."""
    member = SimpleNamespace(
        resident_slot_id=2,
        login_lock=threading.Lock(),
        sign_ins=1,
        process_generation=0,
        thread_id=_THREAD,
    )
    state = SimpleNamespace(
        lock=nullcontext(), member=lambda _thread: (SimpleNamespace(spec=None), member)
    )
    copying, go_on = threading.Event(), threading.Event()
    order: list[str] = []

    def read(*_args: Any, **_who: Any) -> None:
        copying.set()
        assert go_on.wait(60)
        order.append("copied")

    monkeypatch.setattr(kept_logins, "read_kept_login", read)

    def take() -> None:
        take_new_sign_in(state, _LocalSandbox(), _THREAD, runtime_id="codex", slot_id=2)  # type: ignore[arg-type]

    def start() -> None:
        with _starting(state, member):
            order.append("started")

    threads = [threading.Thread(target=take), threading.Thread(target=start)]
    threads[0].start()
    assert copying.wait(30)
    threads[1].start()
    threads[1].join(0.2)
    assert order == []
    go_on.set()
    for thread in threads:
        thread.join(30)
    assert order == ["copied", "started"]


def test_a_copy_does_not_wait_for_a_start_for_ever(monkeypatch) -> None:
    member = SimpleNamespace(
        resident_slot_id=2, login_lock=threading.Lock(), sign_ins=0, process_generation=0
    )
    state = SimpleNamespace(
        lock=nullcontext(), member=lambda _thread: (SimpleNamespace(spec=None), member)
    )
    monkeypatch.setattr(member_sign_ins, "COPY_WAIT_S", 0.01)
    with (
        _starting(state, member),
        pytest.raises(SessionBusy),
    ):
        take_new_sign_in(state, _LocalSandbox(), _THREAD, runtime_id="codex", slot_id=2)  # type: ignore[arg-type]


# ── through a real sandbox manager ─────────────────────────────────────────


class _SignedInOnly(StandInTransportFactory):
    """Opens a CLI only once a login is there, as the status command says."""

    def __init__(self) -> None:
        super().__init__()
        self.signed_in = False

    def open(self, spec: Any, launch: Any, *, deadline: Any = None, **options) -> Any:
        if not self.signed_in:
            self.opened.append(launch)
            raise SubscriptionSignInRequired(required_vendor("codex"), kept=True)
        return super().open(spec, launch, deadline=deadline, **options)


class _Login(RecordingTerminalProcess):
    """The CLI's login command: it writes the login, or fails."""

    def __init__(self, cli: _SignedInOnly, code: int) -> None:
        super().__init__()
        self.cli, self.code = cli, code

    def wait(self) -> int:
        if self.code == 0:
            self.cli.signed_in = True
        return self.code


@pytest.fixture
def manager(monkeypatch):
    cli = _SignedInOnly()
    supervisor = hooked_supervisor(StandInManager(), transport_factory=cli)
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="secret",
        shared_session_supervisor=supervisor,
    )
    client = SandboxManagerClient("http://testserver", "secret")
    client._client.close()
    client._client = TestClient(app, headers=client._client.headers)
    ended = threading.Event()
    record = member_sign_ins.on_sign_in_end

    def then_tell(state: Any, thread_id: str) -> Any:
        inner = record(state, thread_id)

        def done(result: dict[str, Any]) -> None:
            inner(result)
            ended.set()

        return done

    monkeypatch.setattr(
        supervisor, "on_sign_in_end", lambda thread: then_tell(supervisor.state, thread)
    )
    monkeypatch.setattr(RetainedChatBackend, "base_env", lambda _self: {})

    def sign_in(code: int = 0) -> str:
        """The owner runs the login in the chat's Terminal, until it ends; the terminal's id."""
        monkeypatch.setattr(
            RetainedChatBackend, "spawn_terminal", lambda *_a, **_k: _Login(cli, code)
        )
        ended.clear()
        answer = client._client.post(
            f"http://testserver/workspaces/{_THREAD}/terminals",
            json={"sign_in": {"runtime_id": "codex", "slot_id": 0, "thread_id": _THREAD}},
        )
        assert answer.status_code == 200, answer.text
        assert ended.wait(5)
        return answer.json()["id"]

    yield SimpleNamespace(client=client, supervisor=supervisor, cli=cli, sign_in=sign_in)
    client.close()


def _through(host: _Host, manager: Any) -> None:
    """Give the harness's turn the real sandbox manager in place of its stand-in."""
    configure = host.configure

    def real(control: Any, supervisor: Any, finish: Any) -> None:
        configure(control, supervisor, finish)
        for name in ("acquire_shared", "abandon_shared", "sign_in_wait"):
            getattr(supervisor, name).side_effect = getattr(manager.client, name)

        def ensure(thread_id: str, **kwargs: Any) -> dict[str, Any]:
            host.starts.append((host.now, kwargs["launch"]))
            answer = manager.client.ensure_shared_resident(thread_id, **kwargs)
            return {**answer, "context_status": "restored"}

        supervisor.ensure_shared_resident.side_effect = ensure

    host.configure = real  # type: ignore[method-assign]


def test_a_real_sandbox_manager_lets_the_turn_go_on_after_the_terminals_login(
    monkeypatch, manager
) -> None:
    host = _Host(monkeypatch)
    _through(host, manager)
    # A login that fails first does not count.
    host.plan = [(10.0, lambda: manager.sign_in(1)), (30.0, manager.sign_in)]
    result, _control, finish = host.run(monkeypatch)
    assert result == 0
    assert finish.call_args.args[0] == "succeeded"
    assert [round(at) for at, _launch in host.starts] == [0, 30]
    member = manager.supervisor.state.members[_THREAD].members[_THREAD]
    assert member.sign_ins == 1


def test_a_real_sandbox_manager_passes_the_owners_stop_to_the_wait(monkeypatch, manager) -> None:
    host = _Host(monkeypatch)
    _through(host, manager)

    def stop() -> None:
        host.stopped = True  # what the control plane's heartbeat then says
        assert manager.supervisor.stop_turn(_THREAD, owner=f"attempt:{_JOB.attempt_id}") is False

    host.plan = [(45.0, stop)]
    result, _control, finish = host.run(monkeypatch)
    assert result == 0
    assert host.now < 47
    assert finish.call_args.args[0] == "cancelled"


def test_the_waiting_turn_keeps_its_sandbox_from_an_idle_stop(monkeypatch, manager) -> None:
    host = _Host(monkeypatch)
    _through(host, manager)
    group: list[Any] = []

    def look() -> None:
        found = manager.supervisor.state.members[_THREAD]
        group.append((found.idle_deadline, found.lifecycle.is_quiescent()))

    host.plan = [(5.0, look), (10.0, manager.sign_in)]
    host.run(monkeypatch)
    assert group == [(None, False)]


def test_a_real_refusal_carries_the_count_from_before_its_start(monkeypatch, manager) -> None:
    host = _Host(monkeypatch)
    _through(host, manager)
    refuse = manager.cli.open

    def login_ends_meanwhile(*args: Any, **kwargs: Any) -> Any:
        try:
            return refuse(*args, **kwargs)
        except SubscriptionSignInRequired:
            manager.sign_in()
            raise

    monkeypatch.setattr(manager.cli, "open", login_ends_meanwhile)
    result, _control, _finish = host.run(monkeypatch)
    assert result == 0
    assert [at for at, _launch in host.starts] == [0, 0]


def test_a_start_is_told_of_the_sign_in_its_owner_has_open(monkeypatch, manager) -> None:
    """A message sent while the owner signs in must not end the sign-in."""
    host = _Host(monkeypatch)
    _through(host, manager)
    told: list[bool] = []
    refuse = manager.cli.open
    supervisor = manager.supervisor
    ended: list[Any] = []

    def opened(*args: Any, sign_in_open: bool, **kwargs: Any) -> Any:
        told.append(sign_in_open)
        try:
            return refuse(*args, sign_in_open=sign_in_open, **kwargs)
        except SubscriptionSignInRequired:
            # One terminal stays open; a sign-in in another starts the CLI again.
            ended.append(member_sign_ins.on_sign_in_end(supervisor.state, _THREAD))
            manager.sign_in()
            raise

    monkeypatch.setattr(manager.cli, "open", opened)
    result, _control, _finish = host.run(monkeypatch)

    assert result == 0
    assert told == [False, True]
    ended[0]({"exit_code": 1})
    assert supervisor.state.members[_THREAD].members[_THREAD].open_sign_ins == 0


def test_a_terminal_counts_once_however_often_it_reports_its_end() -> None:
    state = SimpleNamespace(
        lock=nullcontext(),
        members={
            _THREAD: SimpleNamespace(
                members={_THREAD: (member := SimpleNamespace(sign_ins=0, open_sign_ins=0))}
            )
        },
    )
    ended = member_sign_ins.on_sign_in_end(state, _THREAD)  # type: ignore[arg-type]
    assert member.open_sign_ins == 1
    ended({"exit_code": 0})
    ended({"exit_code": 0})
    assert member.sign_ins == 1
    for code in (1, None):
        member_sign_ins.on_sign_in_end(state, _THREAD)({"exit_code": code})  # type: ignore[arg-type]
    assert (member.sign_ins, member.open_sign_ins) == (1, 0)
    # A chat that has left the sandbox.
    member_sign_ins.on_sign_in_end(state, "athr_gone")({"exit_code": 0})  # type: ignore[arg-type]


def test_an_unknown_chat_or_an_old_lease_is_a_lost_lease(manager) -> None:
    with pytest.raises(SessionLeaseLost):
        manager.supervisor.sign_in_wait("athr_gone", "lease")
    with pytest.raises(SandboxManagerError) as refused:
        manager.client.sign_in_wait("athr_gone", token="lease")
    assert (refused.value.status_code, refused.value.refusal) == (409, ACTIVATION_UNKNOWN)


def test_the_refusal_says_the_count_and_is_told_apart_from_any_other() -> None:
    refusal = SubscriptionSignInRequired(required_vendor("codex"))
    refusal.sign_ins = 3
    answer = supervisor_error(refusal)
    assert answer.status_code == 503
    sent = httpx.Response(503, headers=answer.headers)
    assert SignInNeeded.read(sent.headers) == SignInNeeded(sign_ins=3)
    assert SignInNeeded.read(httpx.Response(503).headers) is None


# ── a newer sign-in and a live process ─────────────────────────────────────


def _login(name: str, *before: str) -> KeptLogin:
    """The sign-in ``name`` as a claim carries it, with the ones kept before it."""
    data = f'{{"tokens":"{name}"}}'.encode()
    return KeptLogin(
        runtime="codex",
        state="kept",
        content=encode_login(data),
        digest=login_digest(data),
        previous=tuple(login_digest(f'{{"tokens":"{old}"}}'.encode()) for old in before),
    )


class _LiveChat:
    """One chat's turns, through the runner and a real sandbox manager, on one login dir."""

    def __init__(self, monkeypatch: Any, manager: Any, login: Any) -> None:
        self.monkeypatch, self.manager, self.login = monkeypatch, manager, login
        self.host = _Host(monkeypatch, refusals=0)
        #: How many of the next steps on the login, at a start, fail.
        self.failing_starts = 0
        self.clock = 1000.0
        monkeypatch.setattr(member_sign_ins, "time", SimpleNamespace(monotonic=lambda: self.clock))
        self.backend = SimpleNamespace(gid=1)
        _through(self.host, manager)
        self.actions: list[str] = []
        self.compared = 0
        self.residency = 10
        self.sandbox: dict[str, Any] | None = None
        manager.cli.signed_in = True
        monkeypatch.setattr(kept_logins, "member_login_dir", lambda *_: str(login))
        # The stand-in compares every field; the product's transport names what keeps a process.
        monkeypatch.setattr(
            StandInTransport,
            "compatible_with",
            lambda held, launch: not held.incompatible_fields(launch),
        )
        monkeypatch.setattr(StandInManager, "exec_capture", self._exec, raising=False)
        opened = manager.cli.open

        def takes_the_kept_one_in(spec: Any, launch: Any, **options: Any) -> Any:
            # As the product's own transports do before they start the CLI.
            failed = False
            if launch.kept_login is not None:
                failed = not ResidentTransportFactory(self)._take_kept_login(  # type: ignore[arg-type]
                    spec, launch, launch.kept_login, 1
                )
            transport = opened(spec, launch, **options)
            transport.kept_login_failed = failed
            return transport

        monkeypatch.setattr(manager.cli, "open", takes_the_kept_one_in)
        configure = self.host.configure

        def recorded(control: Any, supervisor: Any, finish: Any) -> None:
            configure(control, supervisor, finish)
            ensure = supervisor.ensure_shared_resident.side_effect
            control.mark_chat_sandbox_running.return_value = {
                "residency_generation": self.residency
            }
            control.establish_shared_residency.side_effect = self._next_residency

            def answer(*args: Any, **kwargs: Any) -> Any:
                found = ensure(*args, **kwargs)
                self.actions.append(found["resident_action"])
                return {**found, "context_status": found["context_status"] or "live"}

            supervisor.ensure_shared_resident.side_effect = answer
            supervisor.send_step.side_effect = lambda *step, **options: {
                **manager.client.send_step(*step, **options),
                "native_session_id": "native-existing",
            }

        self.configure = recorded

    def _next_residency(self, **_sandbox: Any) -> dict[str, Any]:
        self.residency += 1
        return {"generation": self.residency, "credential": ""}

    def exec_capture(self, spec: Any, argv: list[str], **options: Any) -> Any:
        """A step on the login while the CLI starts."""
        if self.failing_starts:
            self.failing_starts -= 1
            raise SandboxError("the sandbox did not answer")
        return _LocalSandbox().exec_capture(spec, argv, **options)

    def _exec(self, _spec: Any, argv: list[str], **options: Any) -> Any:
        self.compared += 1
        return _LocalSandbox().exec_capture(_spec, argv, **options)

    def turn(self, kept: KeptLogin) -> str:
        """Run a turn whose claim brings ``kept``; how it came by its process."""
        attempt = len(self.actions) + 1
        result, control, _supervisor, _finish = _run_shared_boundary_case(
            self.monkeypatch,
            0,
            None,
            "codex",
            configure=self.configure,
            heart=self.host.heart,
            thread_sandbox=self.sandbox,
            job_changes=_ON_A_PLAN
            | {"kept_login": kept, "attempt_id": attempt, "job_id": f"ajob_{attempt}"},
        )
        assert result == 0
        self.sandbox = {
            **control.reserve_chat_sandbox.call_args.args[0],
            "generation": 1,
            "container_id": "container-shared",
        }
        return self.actions[-1]

    def holds(self, name: str, marker: str | None = None) -> None:
        """What a CLI or a login command wrote; ``marker`` as the host marked it since."""
        self.login.mkdir(exist_ok=True)
        (self.login / "auth.json").write_bytes(f'{{"tokens":"{name}"}}'.encode())
        if marker is not None:
            (self.login / KEPT_LOGIN_MARKER).write_text(marker)

    @property
    def held(self) -> str:
        return json.loads((self.login / "auth.json").read_bytes())["tokens"]


@pytest.fixture
def chat(monkeypatch, manager, tmp_path) -> _LiveChat:
    """A chat that has run a turn on the kept sign-in ``first``; its process is alive."""
    live = _LiveChat(monkeypatch, manager, tmp_path / "logins")
    live.turn(_login("first"))
    assert live.held == "first"
    return live


def test_a_live_chat_starts_again_on_a_sign_in_kept_since(chat) -> None:
    """Another chat refreshed it, or the owner signed in again in Settings."""
    second = _login("second", "first")
    assert chat.turn(second) == "resume"
    assert chat.held == "second"
    assert chat.turn(second) == "reuse"
    assert chat.compared == 1


def test_a_live_chat_starts_again_on_a_sign_in_made_in_its_terminal(chat) -> None:
    chat.manager.sign_in()
    chat.holds("in the terminal", login_digest(b'{"tokens":"in the terminal"}'))
    # This claim was made before the sign-in was kept: it does not put the older one back.
    assert chat.turn(_login("first")) == "resume"
    assert chat.held == "in the terminal"
    assert chat.turn(_login("in the terminal", "first")) == "reuse"


def test_an_agent_that_reads_its_new_login_itself_keeps_running() -> None:
    """Claude Code does, and a restart would end the commands it left in the background."""
    member = SimpleNamespace(
        transport=SimpleNamespace(alive=True, kept_login_failed=False),
        sign_ins=1,
        cli_sign_ins=0,
        cli_compared="",
        cli_compare_after=0.0,
        open_sign_ins=0,
        process_generation=1,
        login_lock=threading.Lock(),
        thread_id=_THREAD,
        resident_slot_id=0,
    )
    state = SimpleNamespace(lock=nullcontext())
    for runtime, restarts in (("claude-code", False), ("antigravity", True), ("codex", True)):
        launch = SimpleNamespace(runtime_id=runtime, kept_login=None, inference_subscription=True)
        refused = pytest.raises(SandboxError, match="differs: sign_in")
        with (
            refused if restarts else nullcontext(),
            member_sign_ins.starting_cli(
                state,  # type: ignore[arg-type]
                SimpleNamespace(),  # type: ignore[arg-type]
                member,  # type: ignore[arg-type]
                launch,  # type: ignore[arg-type]
                borrow_only=True,
            ),
        ):
            pass


def test_a_chats_own_refresh_does_not_restart_its_agent(chat) -> None:
    refreshed = _login("refreshed", "first")
    chat.holds("refreshed", refreshed.digest)
    assert chat.turn(refreshed) == "reuse"
    # A claim made before the refresh was stored changes nothing either.
    assert chat.turn(_login("first")) == "reuse"
    assert chat.held == "refreshed"


def test_a_refresh_not_given_yet_is_not_replaced(chat) -> None:
    chat.holds("refreshed")
    assert chat.turn(_login("first")) == "reuse"
    assert chat.held == "refreshed"


@pytest.mark.parametrize("state", ["none", "forgotten"])
def test_a_forgotten_sign_in_leaves_a_live_chat_until_its_next_start(chat, state) -> None:
    gone = KeptLogin(runtime="codex", state=state, previous=(_login("first").digest,))
    assert chat.turn(gone) == "reuse"


def test_a_live_chat_that_could_not_be_compared_is_compared_again_later(chat, monkeypatch) -> None:
    second = _login("second", "first")

    def fails(*_args: Any, **_options: Any) -> Any:
        chat.compared += 1
        raise SandboxError("the sandbox did not answer")

    with monkeypatch.context() as slow:
        slow.setattr(StandInManager, "exec_capture", fails, raising=False)
        assert chat.turn(second) == "reuse"
        # A slow sandbox is not asked again with each message.
        assert chat.turn(second) == "reuse"
    assert chat.compared == 1
    chat.clock += 60
    assert chat.turn(second) == "resume"
    assert chat.held == "second"


def test_a_start_that_could_not_take_the_new_sign_in_is_made_good_later(chat) -> None:
    second = _login("second", "first")
    chat.failing_starts = 1
    assert chat.turn(second) == "resume"
    assert chat.held == "first"
    assert chat.turn(second) == "reuse"
    chat.clock += 60
    assert chat.turn(second) == "resume"
    assert chat.held == "second"
    chat.clock += 60
    assert chat.turn(second) == "reuse"


def test_a_live_chat_does_not_start_again_while_a_sign_in_is_open_in_its_terminal(chat) -> None:
    """The start would end the login command, and the vendor's code with it."""
    ended = chat.manager.supervisor.on_sign_in_end(_THREAD)
    second = _login("second", "first")
    assert chat.turn(second) == "reuse"
    ended({"exit_code": 1})
    assert chat.turn(second) == "resume"
    assert chat.held == "second"


def test_a_sign_in_whose_terminal_could_not_open_is_not_open(chat, monkeypatch) -> None:
    def refuses(*_args: Any, **_options: Any) -> Any:
        raise SandboxError("no terminal here")

    monkeypatch.setattr(RetainedChatBackend, "spawn_terminal", refuses)
    answer = chat.manager.client._client.post(
        f"http://testserver/workspaces/{_THREAD}/terminals",
        json={"sign_in": {"runtime_id": "codex", "slot_id": 0, "thread_id": _THREAD}},
    )
    assert answer.status_code >= 400
    assert chat.turn(_login("second", "first")) == "resume"


def test_a_live_chat_whose_refresh_was_kept_and_not_marked_is_marked(chat) -> None:
    """The answer to its copy was lost. Its next refresh has to name that copy as its base."""
    chat.holds("refreshed")
    refreshed = _login("refreshed", "first")
    assert chat.turn(refreshed) == "reuse"
    assert (chat.login / KEPT_LOGIN_MARKER).read_text() == refreshed.digest
