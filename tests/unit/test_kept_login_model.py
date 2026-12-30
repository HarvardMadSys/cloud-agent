"""Random histories of one owner's kept sign-in and three chats, against what must always hold.

The host's half is the product's: its scripts on a real directory, the check before a live CLI is
lent, and the copy at a turn's end. The control plane's row is a small copy of the SQL around
``decide_copy``. Uploads and answers get lost, claims are read before other things happen, and
sandboxes stop.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest

import cloud_agent_host.kept_logins as host_kept
from cloud_agent.domain.kept_logins import decide_copy
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.supervisor import member_sign_ins
from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt
from cloud_agent_shared.kept_logins import (
    KEPT_LOGIN_MARKER,
    KEPT_LOGIN_NEW,
    REMEMBERED_COPIES,
    KeptLogin,
    decode_login,
    encode_login,
    login_digest,
)

if TYPE_CHECKING:
    from pathlib import Path

_STARTED = 1_700_000_000
#: Runs by default. ``KEPT_LOGIN_SEEDS=5000`` runs that many instead.
_SEEDS = int(os.environ.get("KEPT_LOGIN_SEEDS", "12"))


def _file(signed_in: int, refreshes: int, by: str = "") -> bytes:
    """A login: when its owner signed in, and how often it was refreshed since, by whom last."""
    return json.dumps({"signed_in": signed_in, "refreshes": refreshes, "by": by}).encode()


@dataclass
class _Row:
    """The owner's row in the control plane."""

    now: Any
    data: bytes | None = None
    previous: list[str] = field(default_factory=list)
    signed_in_at: int = 0
    exists: bool = False
    #: When the owner last forgot the sign-in.
    forgotten_at: int = 0
    #: What must never happen and did: the runner would swallow an error raised here.
    wrong: list[str] = field(default_factory=list)

    @property
    def digest(self) -> str | None:
        return login_digest(self.data) if self.data else None

    def _remember(self, digest: str | None) -> None:
        if digest is not None:
            self.previous = [digest, *self.previous][:REMEMBERED_COPIES]

    def keep(self, data: bytes, base: str | None, signed_in_at: int | None) -> bool:
        digest = login_digest(data)
        decision = "signed_in"
        if self.exists:
            decision = decide_copy(
                current=self.digest,
                previous=self.previous,
                last_signed_in_at=self.signed_in_at,
                digest=digest,
                base=base,
                signed_in_at=signed_in_at,
            )
        if decision == "superseded":
            self._remember(base or digest)
        if decision in ("stored", "signed_in"):
            made = json.loads(data)["signed_in"]
            if made <= self.forgotten_at:
                self.wrong.append("a forgotten sign-in came back")
            if self.data is not None and made < json.loads(self.data)["signed_in"]:
                self.wrong.append("an older sign-in won")
            if self.digest != digest:
                self._remember(self.digest)
            if decision == "signed_in":
                self.signed_in_at = self.now() if signed_in_at is None else signed_in_at
            self.data, self.exists = data, True
        return decision in ("stored", "signed_in", "unchanged")

    def forget(self) -> None:
        if self.data is not None:
            self._remember(self.digest)
            self.data = None
            self.signed_in_at = self.forgotten_at = self.now()

    def claim(self) -> KeptLogin:
        if not self.exists:
            return KeptLogin(runtime="codex", state="none")
        shared = {"previous": tuple(self.previous), "signed_in_at": self.signed_in_at}
        if self.data is None:
            return KeptLogin(runtime="codex", state="forgotten", **shared)
        return KeptLogin(
            runtime="codex",
            state="kept",
            content=encode_login(self.data),
            digest=login_digest(self.data),
            **shared,
        )


class _World:
    def __init__(self, seed: int, root: Path) -> None:
        self.random = random.Random(seed)
        self.clock = _STARTED
        self.faults = True
        self.row = _Row(now=lambda: self.clock)
        self.chats = [_Chat(self, root / str(index), str(index)) for index in range(3)]

    def fails(self, chance: float) -> bool:
        return self.faults and self.random.random() < chance

    def tick(self) -> int:
        self.clock += self.random.choice((2, 30, 90))
        return self.clock

    def sign_in_elsewhere(self) -> None:
        now = self.tick()
        self.row.keep(_file(now, 0), None, now)

    def forget(self) -> None:
        self.tick()
        self.row.forget()

    def step(self) -> None:
        chat = self.random.choice(self.chats)
        self.random.choices(
            (chat.turn, chat.sign_in, self.sign_in_elsewhere, self.forget, chat.dies, chat.stops),
            (12, 3, 2, 1, 1, 1),
        )[0]()


class _Chat:
    """One chat: its login directory, its CLI, and what the host keeps of its member."""

    def __init__(self, world: _World, login: Path, name: str) -> None:
        self.world, self.login, self.name = world, login, name
        self.uses: bytes | None = None
        #: What each restart of a live CLI was for, since the CLI last ended by itself.
        self.restarted_for: list[tuple[str, int]] = []
        self.sync_failed = False
        self.member = SimpleNamespace(
            thread_id=name,
            resident_slot_id=0,
            transport=None,
            process_generation=0,
            sign_ins=0,
            cli_sign_ins=0,
            cli_compared="",
            cli_compare_after=0.0,
            open_sign_ins=0,
            login_lock=threading.Lock(),
        )
        group = SimpleNamespace(spec=self, members={name: self.member})
        self.state = SimpleNamespace(
            lock=threading.RLock(),
            manager=self,
            members={name: group},
            member=lambda _thread: (group, self.member),
        )
        self.backend = SimpleNamespace(gid=1)
        self.group = group

    # ── the sandbox ──

    def exec_capture(self, _spec: Any, argv: list[str], **options: Any) -> Any:
        if self.world.fails(0.05):
            raise SandboxError("the sandbox did not answer")
        return subprocess.run(
            argv, input=options.get("input_bytes"), capture_output=True, check=False, timeout=30
        )

    @property
    def held(self) -> bytes | None:
        path = self.login / "auth.json"
        return path.read_bytes() if path.exists() else None

    def _writes(self, data: bytes) -> None:
        self.login.mkdir(parents=True, exist_ok=True)
        (self.login / "auth.json").write_bytes(data)

    # ── what happens to it ──

    def dies(self) -> None:
        self.member.transport = None
        self.restarted_for.clear()

    def stops(self) -> None:
        """The sandbox stops: its login was in memory only."""
        self.dies()
        shutil.rmtree(self.login, ignore_errors=True)

    def sign_in(self) -> None:
        """The owner signs in, in this chat's Terminal; the control plane then asks for it."""
        ended = member_sign_ins.on_sign_in_end(self.state, self.name)  # type: ignore[arg-type]
        if self.world.fails(0.2):
            self.turn()  # A message sent while the login is open.
        now = self.world.tick()
        self._writes(_file(now, 0))
        marker = self.login / KEPT_LOGIN_MARKER
        marker.write_text(KEPT_LOGIN_NEW)
        os.utime(marker, (now, now))
        ended({"exit_code": 0})
        if self.world.fails(0.2):
            return
        try:
            copy = member_sign_ins.take_new_sign_in(
                self.state,  # type: ignore[arg-type]
                self,  # type: ignore[arg-type]
                self.name,
                runtime_id="codex",
                slot_id=0,
            )
        except SandboxError:
            return
        if copy is not None and not self.world.fails(0.3):
            self.world.row.keep(copy.data, None, copy.signed_in_at)

    def turn(self) -> None:
        kept = self.world.row.claim()
        if self.world.fails(0.15):
            # The claim waits for its sandbox, and is older than what happens meanwhile.
            self.world.random.choice((self.world.sign_in_elsewhere, self.world.forget))()
        launch = SimpleNamespace(runtime_id="codex", kept_login=kept, inference_subscription="x")
        reason = (kept.digest, self.member.sign_ins)
        try:
            with self._starting(launch, borrow_only=True):
                if self.member.transport is None:
                    raise SandboxError("no live process")
        except SandboxError:
            if self.member.transport is not None:
                assert not self.member.open_sign_ins, "the sign-in's end asks for the restart"
                assert self.sync_failed or reason not in self.restarted_for, "restarted twice"
                self.restarted_for.append(reason)
            with self._starting(launch, borrow_only=False):
                self._start(kept)
        if self.uses is None:
            return
        if self.world.random.random() < 0.3 and self.uses == self.held and self._knows_its_base():
            login = json.loads(self.uses)
            self.uses = _file(login["signed_in"], login["refreshes"] + 1, self.name)
            self._writes(self.uses)
        if self.world.fails(0.25):
            self.world.random.choice(
                (self.world.sign_in_elsewhere, self.world.forget, self.sign_in)
            )()
        self.world.tick()
        if not self.world.fails(0.15):
            job = SimpleNamespace(kept_login=kept, thread_id=self.name, job_id="ajob")
            heart = SimpleNamespace(cancel_requested=False)
            _SharedLiveAttempt._give_kept_login(
                SimpleNamespace(job=job, control=self, heart=heart),  # type: ignore[arg-type]
                self,  # type: ignore[arg-type]
                "lease",
            )

    def _knows_its_base(self) -> bool:
        """Not after an answer was lost and the mark that makes up for it failed too.

        A second refresh then names the base of the first, and the first stands: a known limit.
        """
        digest = login_digest(self.held or b"")
        marker = (self.login / KEPT_LOGIN_MARKER).read_text()
        return digest in marker or digest not in (self.world.row.digest, *self.world.row.previous)

    def _starting(self, launch: Any, *, borrow_only: bool) -> Any:
        return member_sign_ins.starting_cli(
            self.state,  # type: ignore[arg-type]
            self.group,  # type: ignore[arg-type]
            self.member,  # type: ignore[arg-type]
            launch,
            borrow_only=borrow_only,
        )

    def _start(self, kept: KeptLogin) -> None:
        before = self.held
        self.sync_failed = False
        try:
            host_kept.sync_kept_login(self, self, kept, **self._who())  # type: ignore[arg-type]
        except SandboxError:
            self.sync_failed = True
        self._never_older(before, self.held, kept)
        self.uses = self.held
        self.member.transport = SimpleNamespace(alive=True, kept_login_failed=self.sync_failed)
        self.member.process_generation += 1

    def _never_older(self, before: bytes | None, after: bytes | None, kept: KeptLogin) -> None:
        if before is None or before == after:
            return
        old = json.loads(before)
        if after is None:
            assert old["signed_in"] <= kept.signed_in_at, "a sign-in made since a Forget was lost"
            return
        new = json.loads(after)
        assert new["signed_in"] >= old["signed_in"], "an older sign-in replaced a newer one"
        if new["signed_in"] == old["signed_in"] and new["by"] in ("", old["by"]):
            assert new["refreshes"] >= old["refreshes"], "a chat's own refresh was undone"

    def _who(self) -> dict[str, Any]:
        return {"slot_id": 0, "thread_id": self.name, "user_uid": 1, "user_gid": 1}

    # ── the runner's two clients ──

    def capture_kept_login(self, _thread: str, *, token: str, timeout_s: float) -> dict[str, Any]:
        copy = host_kept.take_kept_login(self, self, runtime_id="codex", **self._who())  # type: ignore[arg-type]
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
        self, _thread: str, *, token: str, digest: str, over: str, timeout_s: float
    ) -> None:
        host_kept.mark_kept_login(self, self, digest=digest, over=over, **self._who())  # type: ignore[arg-type]

    def keep_subscription_login(
        self,
        *,
        runtime: str,
        content: str,
        base_digest: str | None,
        signed_in_at: int | None,
        timeout_s: float,
    ) -> bool:
        if self.world.fails(0.1):
            self.sign_in()  # Between the copy and the answer to it.
        if self.world.fails(0.2):
            raise httpx.ConnectError("never arrived")
        kept = self.world.row.keep(decode_login(content), base_digest, signed_in_at)
        if self.world.fails(0.15):
            raise httpx.ReadTimeout("the answer was lost")
        return kept


@pytest.mark.parametrize("seed", range(_SEEDS))
def test_every_chat_ends_on_its_owners_latest_sign_in(seed, tmp_path, monkeypatch) -> None:
    world = _World(seed, tmp_path)
    logins = {chat.name: str(chat.login) for chat in world.chats}
    monkeypatch.setattr(host_kept, "member_login_dir", lambda _slot, thread: logins[thread])
    monkeypatch.setattr(member_sign_ins, "time", SimpleNamespace(monotonic=lambda: world.clock))
    for _ in range(40):
        world.step()
    # Everything works from here on, and nobody signs in, forgets or refreshes.
    world.faults = False
    world.random = SimpleNamespace(random=lambda: 1.0, choice=max)  # type: ignore[assignment]
    made = [json.loads(chat.held)["signed_in"] for chat in world.chats if chat.held]
    if world.row.data is not None:
        made.append(json.loads(world.row.data)["signed_in"])
    latest = max(made, default=0)
    for _ in range(3):
        for chat in world.chats:
            chat.turn()
    if latest <= world.row.forgotten_at:
        latest = 0
        # Forgotten: a chat drops the login when its agent next starts.
        for chat in world.chats:
            chat.dies()
            chat.turn()
    refusals = [len(chat.restarted_for) for chat in world.chats]
    for chat in world.chats:
        chat.turn()
        assert chat.uses == chat.held == world.row.data
        assert (json.loads(chat.held)["signed_in"] if chat.held else 0) == latest
    assert world.row.wrong == []
    assert refusals == [len(chat.restarted_for) for chat in world.chats]
