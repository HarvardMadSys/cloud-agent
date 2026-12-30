"""A shared-session supervisor whose member steps are stand-ins, and what each one answers."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from tests.support.sandbox_manager_stand_ins import SharedSupervisor, session_descriptor

from cloud_agent_host.kept_logins import KeptLoginCopy
from cloud_agent_shared.native_memories import NativeMemoryNote

#: What the workspace's history says before a run whose restores the control plane waits for.
POINT = {
    "point": "a" * 40,
    "reason": None,
    "restores": [{"id": "restore-1", "outcome": "done"}],
    "heard": {"since": 5, "until": 9},
}
LOGIN = KeptLoginCopy(data=b"the-login", digest="d" * 64, base=None, signed_in_at=1_700_000_000)


class MemberSupervisor(SharedSupervisor):
    """A supervisor whose steps for a member succeed until it is given a ``failure``."""

    def __init__(self, **stand_ins: Any) -> None:
        super().__init__(**stand_ins)
        self.failure: Exception | None = None
        self.login: KeptLoginCopy | None = LOGIN
        #: Whether this host has no container of a sandbox that it is asked about.
        self.unmade = True
        self.history = SimpleNamespace(point_for_run=self._point_for_run)
        self.turn_leases = SimpleNamespace(
            origin=self._origin,
            holds=lambda _thread_id, _token: True,
            at_work=lambda _thread_id, _token: False,
            is_over=lambda _thread_id, _token: False,
        )

    def _step(self, name: str, thread_id: str, *asked: Any) -> None:
        if self.failure is not None:
            raise self.failure
        self.calls.append((name, thread_id, *asked))

    def _origin(self, thread_id: str, token: str) -> str:
        self._step("turn_leases.origin", thread_id, token)
        return thread_id

    def _point_for_run(self, thread_id: str, token: str, **asked: Any) -> dict[str, Any]:
        self._step("point_for_run", thread_id, token, asked)
        return POINT if asked["unanswered"] else {"point": None, "reason": "busy"}

    def forget_installation(self, thread_id: str, _preparer: Any, *, activation_owner: str) -> None:
        self._step("forget_installation", thread_id, activation_owner)

    def interrupt(self, thread_id: str, token: str) -> None:
        self._step("interrupt", thread_id, token)

    def sign_in_wait(self, thread_id: str, token: str) -> dict[str, Any]:
        self._step("sign_in_wait", thread_id, token)
        return {"sign_ins": 2, "stopped": False}

    def residency_lost(self, thread_id: str, *, generation: int):
        self._step("residency_lost", thread_id, generation)
        return session_descriptor(thread_id)

    def settle(self, thread_id: str, token: str, *, job_id: str, context_status: str):
        self._step("settle", thread_id, token, job_id, context_status)
        return session_descriptor(thread_id)

    def kept_login(
        self, thread_id: str, token: str, *, mark: str | None, over: str
    ) -> KeptLoginCopy | None:
        self._step("kept_login", thread_id, token, mark, over)
        return self.login if mark is None else None

    def native_memories(self, thread_id: str, token: str) -> list[NativeMemoryNote]:
        self._step("native_memories", thread_id, token)
        return [NativeMemoryNote(name="MEMORY.md", content="Tests run with “make”.")]

    def abandon(
        self, thread_id: str, token: str, *, lost: bool, interrupted_job_id: str | None = None
    ):
        self._step("abandon", thread_id, token, lost, interrupted_job_id)
        return session_descriptor(thread_id)

    def stop_in_turn(self, thread_id: str, **fence: Any):
        self._step("stop_in_turn", thread_id, fence)
        return session_descriptor(thread_id)

    def admin_deletion_target_absent(self, thread_id: str, **identity: Any) -> bool:
        self._step("admin_deletion_target_absent", thread_id, identity)
        return self.unmade
