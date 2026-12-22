"""An in-memory stand-in for the storage layer the agent-jobs API tests run on.

Moved out of ``tests/servers/test_agent_jobs_api.py`` (#809), so the route
tests that share it import support code rather than another test module. The
store's own concurrency semantics are pinned by the ``dbtest`` suite.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from tests.support.job_reads import read_job, stream_events
from tests.support.narrow_fakes import newest_turn_preferences
from tests.support.owners import (
    CONNECTION_ID,
    SessionAccounts,
)
from tests.support.storage import AllCapabilities, EmptyAttachments, EmptySkillLibrary, NoAccounts

from cloud_agent.domain.conversation_refusals import (
    ClientRequestConflict,
    ConversationChanged,
    ConversationNotFound,
    SandboxContextLost,
    SessionArchived,
    TurnAlreadyWaiting,
)
from cloud_agent.domain.execution import JobStreamState
from cloud_agent.domain.pending_messages import SettleOutcome
from cloud_agent.domain.thread_stats import summarize_thread
from cloud_agent.goals.models import GoalConflict
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.ports.attempt_commands import AppendedEvents
from cloud_agent.storage.repositories.goals import _pause_detail

_OWNER = "user-owner"
_OTHER = "user-other"
_MCP_ENCRYPTION_KEY = "api-test-mcp-encryption-key"
_MCP_CIPHER = mcp_cipher(_MCP_ENCRYPTION_KEY)
_UPSTREAM_URL = "https://mcp.example.com/mcp/readonly"
_UPSTREAM_TOKEN = "ghu_owner_secret"
_TERM_LIMITS = {"max_sessions": 4, "max_input_bytes": 64 * 1024}  # always advertised
_ENTRY_KEYS = ("turn_no", "phase", "id", "job_id")  # a thread page entry, as SQL keys it


def _goal_row(
    goal: Any,
    *,
    goal_id: str = "goal_1",
    state: str = "active",
    revision: int = 1,
    rounds_used: int = 0,
    pause_reason: str | None = None,
    pause_detail: str | None = None,
) -> dict[str, Any]:
    """The conversation row a goal write leaves, as ``agent_threads`` holds it."""
    return {
        "goal_id": goal_id,
        "objective": goal.objective,
        "state": state,
        "pause_reason": pause_reason,
        "pause_detail": pause_detail,
        "completion_basis": None,
        "completed_by_job_id": None,
        "revision": revision,
        "max_rounds": goal.max_rounds,
        "rounds_used": rounds_used,
        "created_at": None,
        "updated_at": None,
    }


class FakeGoalWakeups:
    """The durable scheduling queue, as the owner-facing writes touch it.

    Consumption has its own unit tests (``tests/unit/test_goal_controller.py``)
    with a store that models the lease and the decision; here the queue only has
    to record what an accepted write owes, so that a route test can assert the
    obligation was written in the same breath as the goal.
    """

    def __init__(self, store: FakeStorage) -> None:
        self._store = store
        self.rows: list[dict[str, Any]] = []

    async def arm(
        self,
        *,
        thread_id: str,
        goal_id: str | None,
        revision: int,
        trigger: str,
        trigger_ref: str,
        waiting_job_id: str | None = None,
        conn: Any | None = None,
    ) -> str | None:
        """Record one obligation, or return the pending one it duplicates."""
        for row in self.rows:
            if (
                row["state"] == "pending"
                and row["thread_id"] == thread_id
                and row["trigger"] == trigger
                and row["trigger_ref"] == trigger_ref
            ):
                return row["id"]
        row = {
            "id": f"wakeup_{len(self.rows) + 1}",
            "thread_id": thread_id,
            "goal_id": goal_id,
            "revision": revision,
            "trigger": trigger,
            "trigger_ref": trigger_ref,
            "state": "pending",
            "waiting_job_id": waiting_job_id,
            "attempts": 0,
            "detail": None,
        }
        self.rows.append(row)
        return row["id"]

    async def claim_wakeups(
        self,
        *,
        limit: int = 1,
        thread_id: str | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> list[dict[str, Any]]:
        """Nothing is consumed here; the decision's own tests own that path."""
        return []

    def invalidate(self, thread_id: str, detail: str) -> None:
        """Pause, clear and resume void every obligation waiting on that goal."""
        for row in self.rows:
            if row["thread_id"] == thread_id and row["state"] == "pending":
                row["state"] = "processed"
                row["detail"] = detail
                row["waiting_job_id"] = None


class FakeGoals:
    """The conversation goal, as the owner routes reach for it.

    Stateful and rule-faithful on purpose: what these routes *are* is the rules
    about identity, revision and state that the Postgres repository applies, so
    a fake that returned a fixed row would make every case pass and prove
    nothing. The rules below are the repository's, restated for one process.
    """

    def __init__(self, store: FakeStorage) -> None:
        self._store = store
        self._next_goal = 1

    def _mint(self) -> str:
        goal_id = f"goal_{self._next_goal}"
        self._next_goal += 1
        return goal_id

    def _owned(self, thread_id: str, user_id: str) -> bool:
        return self._store.thread_owners.get(thread_id) == user_id

    def _goal(self, thread_id: str) -> dict[str, Any] | None:
        return self._store.thread_goals.get(thread_id)

    # -- reads --------------------------------------------------------------
    async def get_goal(self, *, thread_id: str) -> dict[str, Any] | None:
        goal = self._goal(thread_id)
        return None if goal is None else dict(goal)

    async def get_thread_goal_state(self, *, user_id: str, thread_id: str) -> dict[str, Any] | None:
        """The goal and its control version, or ``None`` for a foreign thread.

        The revision is answered even with no goal, because it is what the next
        write's ``expected_revision`` is compared against.
        """
        if not self._owned(thread_id, user_id):
            return None
        return {
            "goal": await self.get_goal(thread_id=thread_id),
            "revision": self._store.goal_revisions.get(thread_id, 0),
        }

    async def has_pending_turn(self, *, thread_id: str, conn: Any | None = None) -> bool:
        return any(
            job["thread_id"] == thread_id and job["state"] in {"queued", "running"}
            for job in self._store.jobs.values()
        )

    # -- owner writes -------------------------------------------------------
    def create_with_job(self, thread_id: str, goal: Any) -> None:
        """The goal a job-creating request writes, in the same transaction."""
        written = _goal_row(goal, goal_id=self._mint(), revision=1)
        self._store.thread_goals[thread_id] = written
        self._store.goal_revisions[thread_id] = written["revision"]

    async def set_goal(
        self,
        *,
        thread_id: str,
        user_id: str,
        goal: Any,
        expected_revision: int | None = None,
    ) -> dict[str, Any] | None:
        if not self._owned(thread_id, user_id):
            return None
        current = self._goal(thread_id)
        revision = self._store.goal_revisions.get(thread_id, 0)
        if expected_revision is not None and expected_revision != revision:
            raise GoalConflict("This goal changed since you read it. Reload and try again.")
        objective_changed = current is None or current["objective"] != goal.objective
        # A goal that had finished is authorized again, even in identical words:
        # the last authorization was spent, so reusing its identity would let an
        # old report look current.
        reauthorized = current is not None and current["state"] == "complete"
        restart = objective_changed or current is None or current["state"] != "paused"
        minted = objective_changed or reauthorized
        written = {
            "goal_id": self._mint() if minted else current["goal_id"],
            "objective": goal.objective,
            "state": "active" if restart else "paused",
            "pause_reason": None if restart else (current["pause_reason"] or "user"),
            "pause_detail": (
                None if restart else (current["pause_detail"] or "the goal was edited while paused")
            ),
            "completion_basis": None,
            "completed_by_job_id": None,
            # Every accepted write moves the control version, even one that
            # only changed the cap.
            "revision": revision + 1,
            # The real store's tri-state: a request that says nothing about the
            # bound leaves the goal's own alone, and only an explicit ``null``
            # lifts it. Reading the field directly would clear it every time.
            "max_rounds": (
                goal.max_rounds
                if goal.states_max_rounds or current is None
                else current["max_rounds"]
            ),
            # Rounds belong to the identity, so a minted one starts from zero.
            "rounds_used": 0 if minted else current["rounds_used"],
            "created_at": (current or {}).get("created_at"),
            "updated_at": None,
        }
        self._store.thread_goals[thread_id] = written
        self._store.goal_revisions[thread_id] = written["revision"]
        self._cancel_queued_rounds(thread_id)
        if restart:
            await self._store.goal_wakeups.arm(
                thread_id=thread_id,
                goal_id=written["goal_id"],
                revision=written["revision"],
                trigger="owner",
                trigger_ref=f"set:{written['revision']}",
            )
        return dict(written)

    async def pause_goal(
        self,
        *,
        thread_id: str,
        revision: int,
        reason: str,
        detail: str | None = None,
    ) -> dict[str, Any] | None:
        current = self._goal(thread_id)
        if current is None or current["revision"] != revision or current["state"] != "active":
            return None
        written = {
            **current,
            "state": "paused",
            "pause_reason": reason,
            "pause_detail": detail if detail is not None else _pause_detail(reason),
            "completion_basis": None,
            "completed_by_job_id": None,
            "revision": revision + 1,
        }
        self._store.thread_goals[thread_id] = written
        self._store.goal_revisions[thread_id] = written["revision"]
        self._cancel_queued_rounds(thread_id)
        self._store.goal_wakeups.invalidate(thread_id, "goal paused")
        return dict(written)

    async def resume_goal(
        self, *, thread_id: str, user_id: str, revision: int
    ) -> dict[str, Any] | None:
        if not self._owned(thread_id, user_id):
            return None
        current = self._goal(thread_id)
        if current is None or current["revision"] != revision or current["state"] != "paused":
            return None
        # The real store's rule, modelled here because the API test has to be
        # able to observe it: a bound the goal has already reached is released
        # by the owner's own resume, and a bound it has not reached is kept.
        bound = current.get("max_rounds")
        spent = bound is not None and int(current.get("rounds_used") or 0) >= bound
        written = {
            **current,
            "max_rounds": None if spent else bound,
            "state": "active",
            "pause_reason": None,
            "pause_detail": None,
            "completion_basis": None,
            "completed_by_job_id": None,
            "revision": revision + 1,
        }
        self._store.thread_goals[thread_id] = written
        self._store.goal_revisions[thread_id] = written["revision"]
        self._store.goal_wakeups.invalidate(thread_id, "superseded by resume")
        await self._store.goal_wakeups.arm(
            thread_id=thread_id,
            goal_id=written["goal_id"],
            revision=written["revision"],
            trigger="owner",
            trigger_ref=f"resume:{written['revision']}",
        )
        return dict(written)

    async def clear_goal(
        self, *, thread_id: str, user_id: str, expected_revision: int | None = None
    ) -> bool:
        if not self._owned(thread_id, user_id):
            return False
        revision = self._store.goal_revisions.get(thread_id, 0)
        if expected_revision is not None and expected_revision != revision:
            raise GoalConflict("This goal changed since you read it. Reload and try again.")
        if self._goal(thread_id) is None:
            return False
        del self._store.thread_goals[thread_id]
        # The version keeps moving: the next write compares against the revision
        # clear left behind, not the one before it.
        self._store.goal_revisions[thread_id] = self._store.goal_revisions.get(thread_id, 0) + 1
        self._cancel_queued_rounds(thread_id)
        self._store.goal_wakeups.invalidate(thread_id, "goal cleared")
        return True

    def _cancel_queued_rounds(self, thread_id: str) -> None:
        """The rounds belong to the goal; when it stops, they stop with it."""
        for job in self._store.jobs.values():
            if (
                job["thread_id"] == thread_id
                and job["state"] == "queued"
                and job.get("turn_source") == "goal"
            ):
                job["state"] = "cancelled"
                job["cancel_requested"] = True


class FakeStorage(EmptySkillLibrary, EmptyAttachments, NoAccounts, AllCapabilities):
    """In-memory stand-in exposing the storage surface the router uses."""

    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = []
        self.archived_threads: dict[str, datetime] = {}
        self.pinned_threads: dict[str, datetime] = {}
        #: The conversation-level goal, exactly as ``agent_threads`` holds it,
        #: and the control version that outlives a cleared one.
        self.thread_goals: dict[str, dict[str, Any]] = {}
        self.goal_revisions: dict[str, int] = {}
        #: Which owner each conversation belongs to, the way
        #: ``agent_threads.user_id`` scopes every goal read and write.
        self.thread_owners: dict[str, str] = {}
        #: How many messages a person has sent each conversation, as
        #: ``agent_threads.user_input_seq`` counts them. Every turn is stamped
        #: with it as it is written; only a person's turn moves it.
        self.thread_input_seqs: dict[str, int] = {}
        self.goal_wakeups = FakeGoalWakeups(self)
        self.goals = FakeGoals(self)
        self.model_preferences = newest_turn_preferences(self.jobs)
        self.turn_telemetry: dict[str, dict[str, Any]] = {}
        self.turn_summaries: dict[int, dict[str, Any]] = {}
        self.attempt_telemetry: dict[str, list[dict[str, Any]]] = {}
        self.attempt_jobs: dict[int, str] = {}
        self.live_fence: tuple[int, int] | None = None
        self.terminal_readiness: dict[int, bool] = {}
        self.thread_workspace_readiness: dict[str, bool] = {}
        self.workspace_start_fences: list[str] = []
        self.sandbox_processes: list[dict[str, Any]] = []
        self.sandbox_admissions: list[dict[str, Any]] = []
        self.sandbox_settlements: list[dict[str, Any]] = []
        self.released: list[tuple[str, int]] = []
        self.mcp_connections: dict[int, dict[str, Any]] = {}
        self.mcp_capabilities: dict[int, dict[str, Any]] = {}
        self.mcp_bindings: dict[str, list[dict[str, Any]]] = {}
        #: The owner's pinned default model, keyed by owner. There is no
        #: last-used half here: it is derived from ``self.jobs``, exactly as the
        #: repository derives it from the newest turn.
        self.session_forks: dict[str, dict[str, Any]] = {}
        #: The owner's waiting messages, and each thread's two queue facts, the
        #: way ``agent_pending_messages`` and ``agent_threads`` hold them.
        self.pending: dict[str, dict[str, Any]] = {}
        self.queue_paused: dict[str, str] = {}
        self.queue_settled: dict[str, str] = {}
        self._next_pending = 1
        #: The owner's account, approved: terminal fences read it.
        self.local_accounts = SessionAccounts()
        self.local_accounts.add(_OWNER)
        self._next_connection = 1
        self._next_event_id = 1
        self._next_job = 1

    # -- MCP connections --
    #
    # Keyed by immutable connection id, which is what a binding names. Labels
    # are display only: two connections to the same service are told apart by
    # id, and nothing here resolves by name.

    async def list_mcp_connections(
        self, *, user_id: str, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        rows = [row for row in self.mcp_connections.values() if row["user_id"] == user_id]
        if not include_deleted:
            rows = [row for row in rows if row["deleted_at"] is None]
        return sorted(rows, key=lambda row: (row["label"], row["id"]))

    async def get_mcp_connection(
        self, *, connection_id: int, user_id: str | None = None
    ) -> dict[str, Any] | None:
        row = self.mcp_connections.get(int(connection_id))
        if row is None or (user_id is not None and row["user_id"] != user_id):
            return None
        return row

    async def get_mcp_capabilities(self, *, connection_id: int) -> dict[str, Any] | None:
        return self.mcp_capabilities.get(int(connection_id))

    async def list_mcp_bindings(self, *, thread_id: str) -> list[dict[str, Any]]:
        return list(self.mcp_bindings.get(thread_id, []))

    async def disconnect_mcp_connection(self, *, connection_id: int, user_id: str) -> bool:
        """Tombstone one connection and clear its secret, as the store does."""
        row = await self.get_mcp_connection(connection_id=connection_id, user_id=user_id)
        if row is None or row["deleted_at"] is not None:
            return False
        launch = row["launch_spec"]
        row.update(
            deleted_at=datetime.now(UTC),
            status="disabled",
            access_token_ciphertext=None,
            refresh_token_ciphertext=None,
            client_secret_ciphertext=None,
            launch_spec=launch
            and {key: value for key, value in launch.items() if key != "env_secrets"},
            auth_config={k: v for k, v in (row["auth_config"] or {}).items() if k != "hint"},
            expires_at=None,
            authorization_epoch=row["authorization_epoch"] + 1,
            credential_version=row["credential_version"] + 1,
            oauth_generation=row["oauth_generation"] + 1,
        )
        return True

    def connect_mcp(
        self,
        *,
        user_id: str,
        label: str = "GitHub",
        template: str | None = "github",
        url: str | None = _UPSTREAM_URL,
        auth_kind: str = "static",
        token: str | None = _UPSTREAM_TOKEN,
        expires_at: datetime | None = None,
        tools: tuple[str, ...] = ("get_issue",),
        status: str = "active",
        error_kind: str = "none",
        error_detail: str | None = None,
        deleted_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Seed one connection and its discovery result, as the flows will.

        A discovery result is seeded with the row because resolution reads the
        two together: a connection with no snapshot offers nothing, and a case
        about *which* tools a job may use would otherwise pass for the wrong
        reason.
        """
        connection_id = self._next_connection
        self._next_connection += 1
        row: dict[str, Any] = {
            "id": connection_id,
            "user_id": user_id,
            "label": label,
            "template": template,
            "transport": "streamable-http",
            "location": "remote",
            "url": url,
            "launch_spec": None,
            "auth_kind": auth_kind,
            "auth_config": {"header_name": "Authorization", "scheme": "Bearer"},
            "status": status,
            "error_kind": error_kind,
            "error_detail": error_detail,
            "access_token_ciphertext": _MCP_CIPHER.encrypt(token) if token else None,
            "refresh_token_ciphertext": None,
            "client_secret_ciphertext": None,
            "expires_at": expires_at,
            "scopes": [],
            "issuer": None,
            "resource": None,
            "refresh_rotates": False,
            "client_auth_method": None,
            "registration": None,
            "credential_version": 1,
            "config_revision": 1,
            "authorization_epoch": 1,
            "oauth_generation": 0,
            "capability_revision": 1,
            "account_label": "octocat",
            "last_login_at": None,
            "created_at": None,
            "updated_at": None,
            "deleted_at": deleted_at,
        }
        self.mcp_connections[connection_id] = row
        if tools:
            self.mcp_capabilities[connection_id] = {
                "connection_id": connection_id,
                "capability_revision": 1,
                "config_revision": 1,
                "protocol_version": "2026-07-28",
                "server_name": template or label,
                "server_version": "1.0",
                "tools": [
                    {
                        "name": name,
                        "description": name,
                        "input_schema": {"type": "object"},
                        "annotations": {},
                    }
                    for name in tools
                ],
                "resources": [],
                "resource_templates": [],
                "prompts": [],
                "support": {},
                "discovered_at": None,
            }
        return row

    def _thread_binding(self, thread_id: str, binding: dict[str, Any]) -> dict[str, Any]:
        """One binding row as ``list_mcp_bindings`` returns it."""
        row = self.mcp_connections[int(binding["connection_id"])]
        return {
            "thread_id": thread_id,
            "connection_id": int(binding["connection_id"]),
            "alias": str(binding["alias"]),
            "enabled": bool(binding.get("enabled", True)),
            "selection_pending": bool(binding.get("selection_pending", False)),
            "config_revision": int(binding["config_revision"]),
            "authorization_epoch": int(binding["authorization_epoch"]),
            "capability_revision": int(binding["capability_revision"]),
            "policy_revision": int(binding.get("policy_revision", 1)),
            "rules": dict(binding.get("rules") or {}),
            "resource_rules": dict(binding.get("resource_rules") or {}),
            "prompt_rules": dict(binding.get("prompt_rules") or {}),
            "label": row["label"],
            "transport": row["transport"],
            "location": row["location"],
            "connection_status": row["status"],
            "error_kind": row["error_kind"],
            "error_detail": row["error_detail"],
            "deleted_at": row["deleted_at"],
        }

    def _binding_summary(self, binding: dict[str, Any]) -> dict[str, Any]:
        """One binding as a job response reports it: who, by alias and label."""
        row = self.mcp_connections[int(binding["connection_id"])]
        return {
            "connection_id": int(binding["connection_id"]),
            "alias": str(binding["alias"]),
            "label": row["label"],
        }

    async def list_repo_grants(self, *, user_id: str) -> list[dict[str, Any]]:
        """No GitHub App installations in these tests, which is the usual state.

        The aggregate integrations endpoint reads them, so the fake has to
        answer: the cases here are about MCP connections, and an absent method
        would fail them for a reason that has nothing to do with what they
        check.
        """
        del user_id
        return []

    # -- owner surface --
    async def create_job(self, **kwargs: Any) -> dict[str, Any]:
        kwargs.pop("attachments", None)
        kwargs.pop("max_queued_turns_per_user", None)
        # Admission writes every turn with its connection; a fixture written
        # straight to the store is the same kind of turn.
        kwargs.setdefault("model_connection_id", CONNECTION_ID)
        job_id = f"ajob_{self._next_job:04d}"
        self._next_job += 1
        thread_id = f"athr_{job_id}"
        bindings = kwargs.pop("mcp_bindings", None) or []
        # ``goal`` is the conversation's, not the turn's: it is written below
        # and read back per request, exactly as ``JOB_SELECT`` reports it.
        goal = kwargs.pop("goal", None)
        self.thread_owners[thread_id] = str(kwargs["user_id"])
        job = {
            "id": job_id,
            "thread_id": thread_id,
            "parent_job_id": None,
            "turn_no": 1,
            "state": "queued",
            "cancel_requested": False,
            "terminal_resume_pending": False,
            "current_attempt_id": None,
            "published_pr_url": None,
            "detail": None,
            "mcp_bindings": sorted(
                (self._binding_summary(binding) for binding in bindings),
                key=lambda summary: (summary["alias"], summary["connection_id"]),
            ),
            "created_at": None,
            "updated_at": None,
            **kwargs,
        }
        # The selection is written once, on the thread, and read per request --
        # the same shape ``agent_mcp_thread_bindings`` has, so a case about a
        # later turn exercises the same lookup the route uses.
        self.mcp_bindings[thread_id] = sorted(
            (self._thread_binding(thread_id, binding) for binding in bindings),
            key=lambda binding: (binding["alias"], binding["connection_id"]),
        )
        job.setdefault("base_sha", None)
        job.setdefault("title", job["task_prompt"].splitlines()[0][:160])
        job.setdefault("metadata", None)
        job.setdefault("execution_profile", "trusted-v1")
        job.setdefault("reasoning_effort", None)
        if goal is not None:
            self.goals.create_with_job(thread_id, goal)
        job["goal"] = self.thread_goals.get(thread_id)
        # As the store counts: the task of a conversation created with a goal is
        # its first message, and the first turn is stamped with the count.
        self.thread_input_seqs[thread_id] = 1 if goal is not None else 0
        job["input_seq_at_create"] = self.thread_input_seqs[thread_id]
        self.jobs[job_id] = job
        self.messages.append(
            {
                "id": len(self.messages) + 1,
                "thread_id": thread_id,
                "job_id": job_id,
                "role": "user",
                "content": job["task_prompt"],
                "created_at": None,
            }
        )
        return self._read(job)

    async def replayed_submission(
        self, *, user_id: str, client_request_id: str, fingerprint: str | None
    ) -> dict[str, Any] | None:
        """The job this owner's key already made, or ``None``; a conflict is raised.

        The routes ask this before their mutable checks, so a fake that did
        not answer it would send every resend down an ``AttributeError``
        instead of the replay the test is about.
        """
        for job in self.jobs.values():
            if job.get("user_id") != user_id:
                continue
            if job.get("client_request_id") != client_request_id:
                continue
            if job.get("client_request_fingerprint") != fingerprint:
                raise ClientRequestConflict
            return self._read(job)
        return None

    async def insert_follow_up(
        self,
        *,
        parent_job_id: str,
        user_id: str,
        prompt: str,
        model: str | None = None,
        reasoning_effort: str | None = None,
        reset_reasoning_effort: bool = False,
        skills: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        yield_to_queued: bool = False,
        client_request_id: str | None = None,
        client_request_fingerprint: str | None = None,
        model_connection_id: str | None = None,
    ) -> dict[str, Any] | None:
        """A person's next turn, as the store's ``insert_follow_up`` appends it.

        Not a storage method. The store calls that function inside the
        transaction that decided to append the turn, the queue's settlement or
        an idle-only message, and this fake's ``settle_queue`` and
        ``submit_message`` call this the same way. The turn is a person's and
        keeps the conversation's runtime; an automatic round is
        :meth:`create_goal_round`'s.
        """
        del attachments  # staged uploads have their own suite; this fake stages none
        requested = self.jobs.get(parent_job_id)
        if requested is None or requested["user_id"] != user_id:
            return None
        if yield_to_queued and await self.goals.has_pending_turn(
            thread_id=str(requested["thread_id"])
        ):
            # Mirrors the store again, and it has to be asked here rather than
            # by the caller: the real one asks it under the thread lock, and a
            # fake that answered from a caller-side read would pass while the
            # window it exists to close stayed open.
            raise TurnAlreadyWaiting
        parent = max(
            (job for job in self.jobs.values() if job["thread_id"] == requested["thread_id"]),
            key=lambda job: job["turn_no"],
        )
        job_id = f"ajob_{self._next_job:04d}"
        self._next_job += 1
        turn_no = (
            max(
                job["turn_no"]
                for job in self.jobs.values()
                if job["thread_id"] == parent["thread_id"]
            )
            + 1
        )
        thread_id = str(parent["thread_id"])
        self.thread_input_seqs[thread_id] = self.thread_input_seqs.get(thread_id, 0) + 1
        # Mirrors the store: a model is named with its source (null being the
        # Gateway), and an omitted model keeps the parent's model and source
        # together, so a follow-up never changes source without being told.
        source = model_connection_id if model else parent.get("model_connection_id")
        job = {
            **parent,
            "id": job_id,
            "parent_job_id": parent["id"],
            "turn_no": turn_no,
            "base_sha": parent["base_sha"],
            "task_prompt": prompt,
            "skills": skills if skills is not None else parent.get("skills"),
            "model": model or parent["model"],
            "model_connection_id": source,
            # Mirrors the store: inherit when omitted, and only the explicit
            # reset clears an effort the thread already carries.
            "reasoning_effort": (
                None
                if reset_reasoning_effort
                else (reasoning_effort or parent.get("reasoning_effort"))
            ),
            "state": "queued",
            "cancel_requested": False,
            "terminal_resume_pending": False,
            "current_attempt_id": None,
            "published_pr_url": None,
            "detail": None,
            # A person's turn, whatever its parent was: it carries the
            # conversation's goal identity and no round of its own.
            "turn_source": "human",
            "goal_id": (self.thread_goals.get(thread_id) or {}).get("goal_id"),
            "goal_round": None,
            "goal_round_kind": None,
            "round_goal_revision": None,
            # A fresh turn has its own report columns, whatever its parent
            # ended on.
            "goal_report_parse": None,
            "goal_report_outcome": None,
            "goal_report_detail": None,
            # Stamped with the count this message moved the conversation to.
            "input_seq_at_create": self.thread_input_seqs[thread_id],
            "created_at": None,
            "updated_at": None,
            "pinned_at": self.pinned_threads.get(parent["thread_id"]),
            # The live goal, under the job's keys, the way every join read
            # reports it.
            "goal": self.thread_goals.get(str(parent["thread_id"])),
            # The child is its own submission, so it carries its own key
            # rather than inheriting the parent's.
            "client_request_id": client_request_id,
            "client_request_fingerprint": client_request_fingerprint,
        }
        self.jobs[job_id] = job
        self.messages.append(
            {
                "id": len(self.messages) + 1,
                "thread_id": job["thread_id"],
                "job_id": job_id,
                "role": "user",
                "content": prompt,
                "created_at": None,
            }
        )
        return self._read(job)

    async def create_goal_round(
        self,
        *,
        thread_id: str,
        goal_id: str,
        revision: int,
        kind: str,
        round_number: int,
        prompt: str,
        client_request_id: str,
        client_request_fingerprint: str,
    ) -> dict[str, Any] | None:
        """One automatic round, as the store's ``create_goal_round`` appends it.

        The only write of a ``goal`` turn. Like the store's, it continues the
        newest turn with that turn's runtime, model, effort, skills and
        metadata, and is stamped with the conversation's input count without
        moving it. A key the
        conversation already used appends nothing, which is how a replayed
        decision finds the round it made. The controller's ``conn`` and
        ``wakeup_id`` are not modelled: nothing consumes this fake's wakeups.
        """
        turns = self._thread_turns(thread_id)
        if not turns:
            return None
        if any(job.get("client_request_id") == client_request_id for job in turns):
            return None
        parent = turns[-1]
        job_id = f"ajob_{self._next_job:04d}"
        self._next_job += 1
        job = {
            **parent,
            "id": job_id,
            "parent_job_id": parent["id"],
            "turn_no": parent["turn_no"] + 1,
            "base_sha": parent["base_sha"],
            "task_prompt": prompt,
            "metadata": dict(parent.get("metadata") or {}),
            "state": "queued",
            "cancel_requested": False,
            "terminal_resume_pending": False,
            "current_attempt_id": None,
            "published_pr_url": None,
            "detail": None,
            "turn_source": "goal",
            "goal_id": goal_id,
            "goal_round": round_number,
            "goal_round_kind": kind,
            "round_goal_revision": revision,
            "goal_report_parse": None,
            "goal_report_outcome": None,
            "goal_report_detail": None,
            "input_seq_at_create": self.thread_input_seqs.get(thread_id, 0),
            "created_at": None,
            "updated_at": None,
            "pinned_at": self.pinned_threads.get(thread_id),
            "goal": self.thread_goals.get(thread_id),
            "client_request_id": client_request_id,
            "client_request_fingerprint": client_request_fingerprint,
        }
        self.jobs[job_id] = job
        self.messages.append(
            {
                "id": len(self.messages) + 1,
                "thread_id": thread_id,
                "job_id": job_id,
                "role": "user",
                "content": prompt,
                "created_at": None,
            }
        )
        return self._read(job)

    # -- Pending messages --
    #
    # The queue the message route writes. A message that is sent becomes a turn
    # through ``insert_follow_up`` above, as the store's settlement sends one,
    # so the cases about a turn's fields keep asserting on the same fake.

    def _thread_turns(self, thread_id: str) -> list[dict[str, Any]]:
        return sorted(
            (job for job in self.jobs.values() if job["thread_id"] == thread_id),
            key=lambda job: job["turn_no"],
        )

    def _thread_live(self, thread_id: str) -> bool:
        return any(job["state"] in ("queued", "running") for job in self._thread_turns(thread_id))

    def _waiting(self, thread_id: str) -> list[dict[str, Any]]:
        return sorted(
            (row for row in self.pending.values() if row["thread_id"] == thread_id),
            key=lambda row: row["position"],
        )

    def _pause(self, thread_id: str, reason: str) -> None:
        """Mirrors ``PAUSE_QUEUE_SQL``: only a queue with something in it, first reason wins."""
        if self._waiting(thread_id):
            self.queue_paused.setdefault(thread_id, reason)

    def _continue_if_idle(self, thread_id: str) -> None:
        turns = self._thread_turns(thread_id)
        if turns and not self._thread_live(thread_id):
            self.queue_paused.pop(thread_id, None)
            self.queue_settled[thread_id] = turns[-1]["id"]

    async def latest_turn(self, *, thread_id: str) -> dict[str, Any] | None:
        turns = self._thread_turns(thread_id)
        return None if not turns else await self.get_job(turns[-1]["id"])

    async def replayed_message(
        self, *, user_id: str, client_request_id: str, fingerprint: str | None
    ) -> dict[str, Any] | None:
        for row in self.pending.values():
            if row["user_id"] == user_id and row["client_request_id"] == client_request_id:
                if row["client_request_fingerprint"] != fingerprint:
                    raise ClientRequestConflict
                return {"message": dict(row)}
        return None

    async def submit_message(
        self,
        *,
        thread_id: str,
        user_id: str,
        prompt: str,
        skill_ids: list[int] | None,
        attachment_ids: list[int] | None,
        model: str | None,
        reasoning_effort: str | None,
        client_request_id: str | None = None,
        client_request_fingerprint: str | None = None,
        require_idle: bool = False,
        expected_latest_job_id: str | None = None,
        reset_reasoning_effort: bool = False,
        skills: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        model_connection_id: str | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> dict[str, Any]:
        turns = self._thread_turns(thread_id)
        if not turns or turns[-1]["user_id"] != user_id:
            raise ConversationNotFound(thread_id)
        if client_request_id is not None:
            made = await self.replayed_submission(
                user_id=user_id,
                client_request_id=client_request_id,
                fingerprint=client_request_fingerprint,
            )
            if made is not None:
                return {"job_id": made["id"]}
            waiting = await self.replayed_message(
                user_id=user_id,
                client_request_id=client_request_id,
                fingerprint=client_request_fingerprint,
            )
            if waiting is not None:
                return waiting
        if thread_id in self.archived_threads:
            raise SessionArchived
        if require_idle:
            sandbox = turns[-1].get("thread_sandbox") or {}
            if (
                turns[-1]["id"] != expected_latest_job_id
                or any(turn["state"] not in ("succeeded", "failed", "cancelled") for turn in turns)
                or self._waiting(thread_id)
                or sandbox.get("workspace_publication_state") != "published"
            ):
                raise ConversationChanged
            made = await self.insert_follow_up(
                parent_job_id=expected_latest_job_id,
                user_id=user_id,
                prompt=prompt,
                model=model,
                model_connection_id=model_connection_id,
                reasoning_effort=reasoning_effort,
                reset_reasoning_effort=reset_reasoning_effort,
                skills=skills,
                attachments=attachments,
                yield_to_queued=True,
                client_request_id=client_request_id,
                client_request_fingerprint=client_request_fingerprint,
            )
            if made is None:
                raise ConversationChanged
            self.queue_paused.pop(thread_id, None)
            self.queue_settled[thread_id] = expected_latest_job_id
            return {"job_id": made["id"]}
        self._continue_if_idle(thread_id)
        message_id = f"apmsg_{self._next_pending:04d}"
        self._next_pending += 1
        self.pending[message_id] = {
            "id": message_id,
            "thread_id": thread_id,
            "user_id": user_id,
            "position": self._next_pending,
            "state": "queued",
            "revision": 1,
            "prompt": prompt,
            "skill_ids": skill_ids,
            "attachment_ids": attachment_ids or None,
            "attachments": [],
            "model": model,
            "model_connection_id": model_connection_id if model else None,
            "reasoning_effort": reasoning_effort,
            "client_request_id": client_request_id,
            "client_request_fingerprint": client_request_fingerprint,
            "last_error": None,
            "created_at": None,
            "updated_at": None,
        }
        return {"message": dict(self.pending[message_id])}

    async def queue_state(self, *, thread_id: str, user_id: str) -> dict[str, Any] | None:
        turns = self._thread_turns(thread_id)
        if not turns or turns[-1]["user_id"] != user_id:
            return None
        return {
            "queue_paused_reason": self.queue_paused.get(thread_id),
            "messages": [dict(row) for row in self._waiting(thread_id)],
        }

    async def settle_queue(
        self, *, thread_id: str, prepared: Any = None, max_queued_turns_per_user: int = 0
    ) -> SettleOutcome:
        """Mirrors the store's settlement, sending through ``insert_follow_up``."""
        turns = self._thread_turns(thread_id)
        if not turns or self._thread_live(thread_id):
            return SettleOutcome()
        latest = turns[-1]
        if self.queue_settled.get(thread_id) != latest["id"]:
            self.queue_settled[thread_id] = latest["id"]
            reason = {"failed": "failed", "cancelled": "stopped"}.get(latest["state"])
            if reason is not None and self._waiting(thread_id):
                self._pause(thread_id, reason)
                return SettleOutcome()
        if thread_id in self.archived_threads or thread_id in self.queue_paused:
            return SettleOutcome()
        waiting = self._waiting(thread_id)
        if not waiting or waiting[0]["state"] != "queued":
            return SettleOutcome()
        head = waiting[0]
        if prepared is None or (
            prepared.message_id,
            prepared.revision,
            prepared.parent_job_id,
        ) != (head["id"], head["revision"], latest["id"]):
            return SettleOutcome(head=dict(head), parent_job_id=latest["id"])
        if prepared.error is not None:
            head.update(state="held", last_error=prepared.error, revision=head["revision"] + 1)
            return SettleOutcome()
        try:
            job = await self.insert_follow_up(
                parent_job_id=latest["id"],
                user_id=head["user_id"],
                prompt=head["prompt"],
                model=prepared.model,
                model_connection_id=prepared.model_connection_id,
                reasoning_effort=prepared.reasoning_effort,
                reset_reasoning_effort=prepared.reset_reasoning_effort,
                skills=prepared.skills,
                attachments=prepared.attachments,
                yield_to_queued=True,
                client_request_id=head["client_request_id"],
                client_request_fingerprint=head["client_request_fingerprint"],
            )
        except SandboxContextLost as exc:
            head.update(state="held", last_error=str(exc), revision=head["revision"] + 1)
            return SettleOutcome()
        except (SessionArchived, TurnAlreadyWaiting):
            return SettleOutcome()
        if job is None:
            return SettleOutcome()
        del self.pending[head["id"]]
        return SettleOutcome(job=job, message_id=head["id"])

    async def _copy_fork_history(
        self, *, source_job_id: str, user_id: str
    ) -> dict[str, Any] | None:
        source = self.jobs.get(source_job_id)
        if source is None or source["user_id"] != user_id:
            return None
        if source["state"] not in {"succeeded", "failed", "cancelled"}:
            return None
        new_thread_id = f"athr_fork_{self._next_job:04d}"
        turns = sorted(
            (
                job
                for job in self.jobs.values()
                if job["thread_id"] == source["thread_id"] and job["turn_no"] <= source["turn_no"]
            ),
            key=lambda job: job["turn_no"],
        )
        copied_id: dict[str, str] = {}
        previous: str | None = None
        for turn in turns:
            copy_id = f"ajob_{self._next_job:04d}"
            self._next_job += 1
            self.jobs[copy_id] = {
                **turn,
                "id": copy_id,
                "thread_id": new_thread_id,
                "parent_job_id": previous,
                "state": (
                    turn["state"]
                    if turn["state"] in {"succeeded", "failed", "cancelled"}
                    else "cancelled"
                ),
                "cancel_requested": False,
                "terminal_resume_pending": False,
                "current_attempt_id": None,
                "published_pr_url": None,
                "fork_source_job_id": turn["id"],
            }
            copied_id[turn["id"]] = copy_id
            previous = copy_id
        source_messages = sorted(
            (
                message
                for message in self.messages
                if message["thread_id"] == source["thread_id"]
                and self.jobs[message["job_id"]]["turn_no"] <= source["turn_no"]
            ),
            key=lambda message: (
                self.jobs[message["job_id"]]["turn_no"],
                0 if message["role"] == "user" else 1,
                message["id"],
            ),
        )
        for message in source_messages:
            self.messages.append(
                {
                    "id": len(self.messages) + 1,
                    "thread_id": new_thread_id,
                    "job_id": copied_id[message["job_id"]],
                    "role": message["role"],
                    "content": message["content"],
                    "created_at": message["created_at"],
                }
            )
        return self.jobs[copied_id[source["id"]]]

    async def prepare_session_fork(
        self,
        *,
        source_job_id: str,
        user_id: str,
        idempotency_key: str,
        side_chat: bool = False,
    ) -> dict[str, Any] | None:
        """Model the new same-container native-fork saga for route tests."""
        source = self.jobs.get(source_job_id)
        if source is None or source["user_id"] != user_id:
            return None
        if source["state"] != "succeeded":
            return {"error": "anchor_not_settled"}
        sandbox = source.get("thread_sandbox")
        if not isinstance(sandbox, dict):
            return {"error": "no_sandbox_group"}
        existing = next(
            (
                row
                for row in self.session_forks.values()
                if row["user_id"] == user_id and row["idempotency_key"] == idempotency_key
            ),
            None,
        )
        if existing is not None:
            return existing
        operation_id = f"asfork_{len(self.session_forks) + 1:04d}"
        operation = {
            "id": operation_id,
            "state": "preparing",
            "user_id": user_id,
            "idempotency_key": idempotency_key,
            "target_side_chat_of": source["thread_id"] if side_chat else None,
            "host": sandbox.get("host", "runner-a"),
            "sandbox_id": sandbox["sandbox_id"],
            "sandbox_generation": sandbox.get("generation", 1),
            "container_id": sandbox["container_id"],
            "runtime_id": sandbox.get("runtime_id", source["runtime"]),
            "runtime_version": sandbox.get("runtime_version"),
            "sandbox_image_digest": sandbox.get("sandbox_image_digest"),
            "resident_slot_capacity": sandbox.get("resident_slot_capacity", 8),
            "memory_limit": sandbox.get("memory_limit", "4g"),
            "cpu_limit": sandbox.get("cpu_limit", "2"),
            "disk_limit_mib": sandbox.get("disk_limit_mib", 0),
            "stop_timeout_seconds": sandbox.get("stop_timeout_seconds", 10),
            "source_thread_id": source["thread_id"],
            "origin_thread_id": sandbox.get("origin_thread_id", source["thread_id"]),
            "source_job_id": source_job_id,
            "source_native_session_id": sandbox["native_session_id"],
            "source_native_turn_no": sum(
                1
                for turn in self.jobs.values()
                if turn["thread_id"] == source["thread_id"]
                and turn["turn_no"] <= source["turn_no"]
                and turn["state"] == "succeeded"
            ),
            "source_activation_generation": sandbox.get("activation_generation", 1),
            "resident_slot_id": sandbox.get("resident_slot_id", 0),
            "target_thread_id": f"athr_fork_{self._next_job:04d}",
            "target_resident_slot_id": 1,
            "group_members": sandbox.get("group_members")
            or [
                {
                    "thread_id": source["thread_id"],
                    "native_session_id": sandbox["native_session_id"],
                    "context_status": "live",
                    "activation_generation": sandbox.get("activation_generation", 1),
                    "process_generation": 1,
                    "residency_generation": 1,
                    "resident_state": "live",
                    "resident_slot_id": sandbox.get("resident_slot_id", 0),
                    "last_settled_job_id": source_job_id,
                }
            ],
            "source_job": source,
        }
        self.session_forks[operation_id] = operation
        return operation

    async def claim_session_fork_materialization(
        self,
        *,
        operation_id: str,
        coordinator_token: str,
        lease_seconds: float,
    ) -> bool:
        operation = self.session_forks.get(operation_id)
        if operation is None or operation["state"] != "preparing":
            return False
        if operation.get("coordinator_token") not in {None, coordinator_token}:
            return False
        operation["coordinator_token"] = coordinator_token
        operation["coordinator_lease_seconds"] = lease_seconds
        return True

    async def establish_session_fork_residencies(
        self, *, operation_id: str, coordinator_token: str, ttl_seconds: float
    ) -> dict[str, Any] | None:
        operation = self.session_forks.get(operation_id)
        if operation is None or operation.get("coordinator_token") != coordinator_token:
            return None
        source = self.jobs[operation["source_job_id"]]
        return {
            "source": {
                "thread_id": operation["source_thread_id"],
                "generation": 11,
                "establishing_attempt_id": f"fork-source:{operation_id}",
                "user_id": source["user_id"],
                "model": source["model"],
            },
            "target": {
                "thread_id": operation["target_thread_id"],
                "generation": 12,
                "establishing_attempt_id": f"fork-target:{operation_id}",
                "user_id": source["user_id"],
                "model": source["model"],
            },
        }

    async def release_residency(self, *, thread_id: str, generation: int, host: str) -> bool:
        return False

    async def record_session_fork_materialized(
        self,
        *,
        operation_id: str,
        coordinator_token: str,
        receipt: dict[str, Any],
    ) -> dict[str, Any] | None:
        operation = self.session_forks.get(operation_id)
        if (
            operation is None
            or operation.get("coordinator_token") != coordinator_token
            or receipt.get("operation_id") != operation_id
        ):
            return None
        operation.update(
            state="materialized",
            coordinator_token=None,
            host_receipt=receipt,
            target_native_session_id=receipt["target_native_session_id"],
            source_process_generation=receipt["source_process_generation"],
            target_process_generation=receipt["target_process_generation"],
        )
        return operation

    async def finalize_session_fork(self, *, operation_id: str) -> dict[str, Any] | None:
        operation = self.session_forks.get(operation_id)
        if operation is None or operation["state"] not in {"materialized", "ready"}:
            return None
        if operation["state"] == "ready":
            return self._read(self.jobs[operation["target_anchor_job_id"]])
        copied = await self._copy_fork_history(
            source_job_id=operation["source_job_id"],
            user_id=operation["user_id"],
        )
        if copied is None or copied["thread_id"] != operation["target_thread_id"]:
            return None
        source_sandbox = self.jobs[operation["source_job_id"]]["thread_sandbox"]
        target_member = {
            "thread_id": copied["thread_id"],
            "native_session_id": operation["target_native_session_id"],
            "context_status": "live",
            "activation_generation": 0,
            "process_generation": operation["target_process_generation"],
            "residency_generation": 12,
            "resident_state": "live",
            "resident_slot_id": operation["target_resident_slot_id"],
            "last_settled_job_id": copied["id"],
        }
        shared_members = [*source_sandbox.get("group_members", []), target_member]
        for child in self.jobs.values():
            if child["thread_id"] == copied["thread_id"]:
                child["thread_sandbox"] = {
                    **source_sandbox,
                    "thread_id": copied["thread_id"],
                    "native_session_id": operation["target_native_session_id"],
                    "resident_slot_id": operation["target_resident_slot_id"],
                    "group_members": shared_members,
                }
        operation.update(state="ready", target_anchor_job_id=copied["id"])
        return self._read(self.jobs[copied["id"]])

    async def get_thread_for_job(
        self,
        *,
        job_id: str,
        user_id: str,
        cursor: str | None = None,
        after: str | None = None,
        limit: int = 50,
        anchor: bool = False,
    ) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        # The real read joins the thread and refuses a deleted conversation.
        if job is None or job["user_id"] != user_id or job.get("deleted_at") is not None:
            return None
        thread_id = job["thread_id"]
        jobs = sorted(
            (
                {**self._read(item), "pinned_at": self.pinned_threads.get(thread_id)}
                for item in self.jobs.values()
                if item["thread_id"] == thread_id
            ),
            key=lambda item: item["turn_no"],
        )
        messages = [m for m in self.messages if m["thread_id"] == thread_id]
        turn = {item["id"]: item["turn_no"] for item in jobs}
        keys = [(n, -1, 0, j) for j, n in turn.items()]  # the page's entries, as SQL keys them
        for m in messages:
            keys.append((turn[m["job_id"]], int(m["role"] != "user"), m["id"], m["job_id"]))
        entries = [dict(zip(_ENTRY_KEYS, k, strict=True)) for k in sorted(keys)[::-1]]
        return {
            **self._fork_source(jobs, user_id),
            "id": thread_id,
            "repo": job["repo"],
            "title": jobs[0].get("title") or jobs[0]["task_prompt"].splitlines()[0],
            "archived_at": self.archived_threads.get(thread_id),
            "created_at": None,
            "updated_at": None,
            "current_turn_no": jobs[-1]["turn_no"],
            "messages": messages,
            "jobs": jobs,
            "_entries": entries,
            "_has_more": False,
        }

    def _fork_source(self, jobs: list[dict[str, Any]], user_id: str) -> dict[str, Any]:
        """As the real read: the conversation the newest copied turn names, if the owner has it.

        This store keeps no thread rows: a deleted job stands for its deleted
        conversation, as in `get_thread_for_job`, and the title is the source
        conversation's, from its first turn, as that read names a thread.
        """
        copies = [job for job in jobs if job.get("fork_source_job_id")]
        source = self.jobs.get(copies[-1]["fork_source_job_id"]) if copies else None
        if source is None or source["user_id"] != user_id or source.get("deleted_at"):
            return {}
        first = min(
            (item for item in self.jobs.values() if item["thread_id"] == source["thread_id"]),
            key=lambda item: item["turn_no"],
        )
        return {
            "forked_from_job_id": source["id"],
            "forked_from_thread_id": source["thread_id"],
            "forked_from_title": first.get("title") or first["task_prompt"].splitlines()[0],
        }

    async def thread_stats(self, *, job_id: str, user_id: str) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        # The real read joins the thread and refuses a deleted conversation.
        if job is None or job["user_id"] != user_id or job.get("deleted_at") is not None:
            return None
        thread_id = job["thread_id"]
        thread_jobs = sorted(
            (item for item in self.jobs.values() if item["thread_id"] == thread_id),
            key=lambda item: item["turn_no"],
        )
        job_ids = [item["id"] for item in thread_jobs]
        attempts = [{"job_id": item["id"], "started_at": None} for item in thread_jobs]
        events = [event for event in self.events if event["job_id"] in set(job_ids)]
        # This stand-in stamps no clocks (``append_event`` stores
        # ``created_at: None``), so timings are zero; the reducer's arithmetic
        # is pinned by ``tests/unit/test_thread_stats.py``.
        return {
            "thread_id": thread_id,
            "stats": summarize_thread(job_ids=job_ids, attempts=attempts, events=events),
        }

    def _read(self, job: dict[str, Any]) -> dict[str, Any]:
        return read_job(job, self.jobs.values())

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        if job is None:
            return None
        return {
            **self._read(job),
            "pinned_at": self.pinned_threads.get(job["thread_id"]),
            "archived_at": self.archived_threads.get(job["thread_id"]),
            # The live goal, under the job's keys — the shape ``JOB_SELECT``
            # gives every read, which is where the claim and the response
            # builder both look for it.
            "goal": self.thread_goals.get(str(job["thread_id"])),
        }

    async def job_stream_page(
        self, *, job_id: str, user_id: str, after_id: int, limit: int
    ) -> tuple[list[dict[str, Any]], JobStreamState] | None:
        job = self.jobs.get(job_id)
        if job is None or job["user_id"] != user_id:
            return None
        events = await self.list_events_after(job_id=job_id, after_id=after_id, limit=limit)
        return stream_events(events), JobStreamState(job["state"], job.get("published_pr_url"))

    async def list_thread_events_after(
        self, *, job_id: str, user_id: str, after_id: int = 0, limit: int = 500
    ) -> list[dict[str, Any]] | None:
        """Every event of the containing thread, labelled by turn."""
        job = self.jobs.get(job_id)
        # The real read joins the thread and refuses a deleted conversation.
        if job is None or job.get("user_id") != user_id or job.get("deleted_at") is not None:
            return None
        thread_id = job.get("thread_id")
        turns = {
            other["id"]: other.get("turn_no") or 1
            for other in self.jobs.values()
            if other.get("thread_id") == thread_id
        }
        rows = [
            {**event, "turn_no": turns[event["job_id"]]}
            for event in self.events
            if event["job_id"] in turns and event["id"] > after_id
        ]
        return sorted(rows, key=lambda row: row["id"])[:limit]

    async def job_turn_telemetry(
        self, *, job_id: str, attempt_id: int | None = None
    ) -> dict[str, Any] | None:
        """Read only the selected job's requested attempt, or its newest one."""
        rows = await self.job_attempts_telemetry(job_id=job_id)
        if attempt_id is not None:
            return next((row for row in rows if row["attempt_id"] == attempt_id), None)
        return rows[-1] if rows else None

    async def job_attempts_telemetry(self, *, job_id: str) -> list[dict[str, Any]]:
        """All attempt windows, retaining their identity for the owner UI."""
        recorded = self.attempt_telemetry.get(job_id)
        if recorded is not None:
            return recorded
        newest = self.turn_telemetry.get(job_id)
        if newest is None:
            return []
        attempt_id = self.jobs[job_id].get("current_attempt_id") or 100
        return [{"attempt_id": attempt_id, "attempt_no": 1, **newest}]

    async def trajectory_timings(
        self, *, job_ids: list[str], user_id: str, max_attempts: int
    ) -> dict[str, Any]:
        """Return the compact, owner-fenced projection used by the timeline."""
        owned = [
            job_id
            for job_id in job_ids
            if (job := self.jobs.get(job_id)) is not None
            and job.get("user_id") == user_id
            and job.get("deleted_at") is None
        ]
        attempts = [
            {"job_id": job_id, **row}
            for job_id in owned
            for row in await self.job_attempts_telemetry(job_id=job_id)
        ]
        compact = []
        if len(attempts) <= max_attempts:
            for row in attempts:
                tool_calls = row.get("tool_calls") or []
                compact.append(
                    {
                        **row,
                        "tool_time_ms": row.get("tool_time_ms"),
                        "tool_calls_truncated": bool(row.get("tool_calls_truncated")),
                        "tool_timing_exact": bool(tool_calls)
                        and all(call.get("timing_source") == "exact" for call in tool_calls),
                    }
                )
        return {
            "owned_count": len(owned),
            "attempt_count": len(attempts),
            "attempts": compact,
        }

    async def record_attempt_resources(
        self, *, attempt_id: int, lease_generation: int, rollup: dict[str, Any]
    ) -> bool:
        """Store one window's rollup, fenced and idempotent like the real store."""
        if not self._fenced(attempt_id, lease_generation):
            return False
        job_id = self.attempt_jobs.get(attempt_id)
        if job_id is None:
            return False
        # Upsert, never append: a rollup describes a closed window, so a
        # retried post is the same window said twice.
        self.turn_telemetry[job_id] = {
            **self.turn_telemetry.get(job_id, {}),
            **rollup,
            "attempt_id": attempt_id,
        }
        return True

    async def record_attempt_turn_summary(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        measurement_id: str,
        report_seq: int,
        state: str,
        summary: dict[str, Any],
    ) -> str:
        """Apply the store's ordering rules to one cumulative snapshot.

        Deliberately a real reimplementation of the ordering rather than a
        dict assignment: the HTTP mapping for ``duplicate`` and ``conflict``
        is only meaningful if the fake can produce them the way the SQL does.
        The database clock, the row lock and the JSONB round trip are what the
        ``dbtest`` suite covers; this covers the contract above the store.
        """
        if not self._fenced(attempt_id, lease_generation):
            return "lease_lost"
        stored = self.turn_summaries.get(attempt_id)
        if stored is None:
            self.turn_summaries[attempt_id] = {
                "seq": report_seq,
                "summary": summary,
                "measurement_id": measurement_id,
                "state": state,
            }
            return "stored"
        if report_seq < stored["seq"]:
            return "conflict"
        if report_seq == stored["seq"]:
            return "duplicate" if stored["summary"] == summary else "conflict"
        if stored["state"] == "final" and state == "collecting":
            return "conflict"
        if stored["measurement_id"] != measurement_id:
            return "conflict"
        self.turn_summaries[attempt_id] = {
            "seq": report_seq,
            "summary": summary,
            "measurement_id": measurement_id,
            "state": state,
        }
        return "stored"

    async def record_thread_sandbox_process(self, **kwargs: Any) -> bool:
        """Record the process RPC under the worker and residency fences."""
        if not self._fenced(kwargs["attempt_id"], kwargs["lease_generation"]):
            return False
        self.sandbox_processes.append(dict(kwargs))
        return True

    async def admit_thread_sandbox_turn(self, **kwargs: Any) -> bool:
        """Record the at-most-once admission RPC under the worker fence."""
        if not self._fenced(kwargs["attempt_id"], kwargs["lease_generation"]):
            return False
        self.sandbox_admissions.append(dict(kwargs))
        return True

    async def settle_thread_sandbox(self, **kwargs: Any) -> dict[str, Any] | None:
        """Record settlement and return the minimal retained mapping response."""
        if not self._fenced(kwargs["attempt_id"], kwargs["lease_generation"]):
            return None
        self.sandbox_settlements.append(dict(kwargs))
        job = self.jobs[kwargs["job_id"]]
        return {
            "thread_id": kwargs["thread_id"],
            "sandbox_id": "asbx_test",
            "generation": kwargs["sandbox_generation"],
            "host": "runner-a",
            "container_name": "freeinference-test",
            "runtime_id": "claude-code",
            "execution_profile": job["execution_profile"],
            "state": "running",
            "context_status": kwargs["context_status"],
            "activation_generation": kwargs["activation_generation"],
            "process_generation": 4,
            "residency_generation": kwargs["residency_generation"],
            "admitted_job_id": kwargs["job_id"],
            "last_settled_job_id": kwargs["job_id"],
            "native_session_id": kwargs["native_session_id"],
        }

    async def list_jobs(
        self,
        *,
        user_id: str,
        limit: int = 50,
        archived: bool = False,
        repo: str | None = None,
        temporary: bool = False,
    ) -> list[dict[str, Any]]:
        jobs = [
            {**self._read(job), "pinned_at": self.pinned_threads.get(job["thread_id"])}
            for job in self.jobs.values()
            if job["user_id"] == user_id
            and (job["thread_id"] in self.archived_threads) is archived
            and (repo is None or job["repo"] == repo)
            and (not temporary or job["repo"] is None)
        ]
        minimum = datetime.min.replace(tzinfo=UTC)
        jobs.sort(
            key=lambda job: (
                job["pinned_at"] is not None,
                job["pinned_at"] or minimum,
                job.get("created_at") or minimum,
            ),
            reverse=True,
        )
        return jobs[:limit]

    async def list_projects(self, *, user_id: str, archived: bool = False) -> list[dict[str, Any]]:
        projects: dict[str, dict[str, Any]] = {}
        for job in self.jobs.values():
            if job["user_id"] != user_id:
                continue
            if (job["thread_id"] in self.archived_threads) is not archived:
                continue
            project = projects.setdefault(
                job["repo"],
                {
                    "repo": job["repo"],
                    "task_count": 0,
                    "active_count": 0,
                    "last_activity_at": None,
                    "pinned_count": 0,
                    "pinned_at": None,
                    "_threads": set(),
                    "_pinned_threads": set(),
                },
            )
            project["_threads"].add(job["thread_id"])
            project["task_count"] = len(project["_threads"])
            if job["state"] in {"queued", "running"}:
                project["active_count"] += 1
            pinned_at = self.pinned_threads.get(job["thread_id"])
            if pinned_at is not None:
                project["_pinned_threads"].add(job["thread_id"])
                project["pinned_count"] = len(project["_pinned_threads"])
                if project["pinned_at"] is None or pinned_at > project["pinned_at"]:
                    project["pinned_at"] = pinned_at
            created = job.get("created_at")
            if created is not None and (
                project["last_activity_at"] is None or created > project["last_activity_at"]
            ):
                project["last_activity_at"] = created
        for project in projects.values():
            project.pop("_threads")
            project.pop("_pinned_threads")
        minimum = datetime.min.replace(tzinfo=UTC)
        return sorted(
            projects.values(),
            key=lambda project: (
                project["pinned_at"] is not None,
                project["pinned_at"] or minimum,
                project["last_activity_at"] or minimum,
            ),
            reverse=True,
        )

    async def set_thread_archived(
        self, *, job_id: str, user_id: str, archived: bool
    ) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        if job is None or job["user_id"] != user_id:
            return None
        thread_id = job["thread_id"]
        if archived:
            archived_at = self.archived_threads.setdefault(thread_id, datetime.now(UTC))
            self._pause(thread_id, "archived")
        else:
            self.archived_threads.pop(thread_id, None)
            archived_at = None
        return {"thread_id": thread_id, "archived_at": archived_at}

    async def set_thread_title(
        self, *, job_id: str, user_id: str, title: str
    ) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        if job is None or job["user_id"] != user_id or job.get("deleted_at") is not None:
            return None
        for item in self.jobs.values():
            if item["thread_id"] == job["thread_id"]:
                item["title"] = title
        return {"thread_id": job["thread_id"], "title": title}

    async def set_thread_pinned(
        self, *, job_id: str, user_id: str, pinned: bool
    ) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        if job is None or job["user_id"] != user_id:
            return None
        thread_id = job["thread_id"]
        if pinned:
            pinned_at = self.pinned_threads.setdefault(thread_id, datetime.now(UTC))
        else:
            self.pinned_threads.pop(thread_id, None)
            pinned_at = None
        return {"thread_id": thread_id, "pinned_at": pinned_at}

    async def request_cancel(self, *, job_id: str, user_id: str | None = None) -> str | None:
        job = self.jobs.get(job_id)
        if job is None or (user_id is not None and job["user_id"] != user_id):
            return None
        if job["state"] in ("queued", "running"):
            self._pause(job["thread_id"], "stopped")
        job["cancel_requested"] = True
        if job["state"] == "queued":
            job["state"] = "cancelled"
            job["terminal_resume_pending"] = True
        return job["state"]

    async def list_events_after(
        self, *, job_id: str, after_id: int = 0, limit: int = 500
    ) -> list[dict[str, Any]]:
        return [
            event for event in self.events if event["job_id"] == job_id and event["id"] > after_id
        ][:limit]

    async def thread_workspace_ready(self, *, thread_id: str) -> bool:
        return self.thread_workspace_readiness.get(thread_id, True)

    async def fence_workspace_start(self, *, thread_id: str) -> tuple[str, int | None] | None:
        self.workspace_start_fences.append(thread_id)
        for job in self.jobs.values():
            sandbox = job.get("thread_sandbox")
            if job.get("thread_id") == thread_id and isinstance(sandbox, dict):
                state = sandbox.get("state")
                if state is None:
                    return None
                if state == "host_revoked":
                    return state, None
                return state, int(sandbox.get("start_seq") or 0) + 1
        return None

    async def fence_terminal_workspace(self, *, attempt_id: int, lease_generation: int) -> bool:
        if not self._fenced(attempt_id, lease_generation):
            return False
        self.terminal_readiness[attempt_id] = False
        return True

    async def mark_terminal_resume_complete(self, *, job_id: str) -> bool:
        job = self.jobs[job_id]
        if not job["terminal_resume_pending"]:
            return False
        job["terminal_resume_pending"] = False
        return True

    # -- worker surface (fenced) --
    def _fenced(self, attempt_id: int, lease_generation: int) -> bool:
        return self.live_fence == (attempt_id, lease_generation)

    # Every executable job belongs to one enrolled host, including this
    # in-memory route fixture.
    async def host_for_attempt(self, *, attempt_id: int) -> dict[str, Any] | None:
        return {"host": "runner-test", "sandbox_manager_url": "http://sandbox_manager.test:8092"}

    async def host_for_job(self, *, job_id: str) -> dict[str, Any] | None:
        return {"host": "runner-test", "sandbox_manager_url": "http://sandbox_manager.test:8092"}

    async def claim_job(
        self,
        *,
        worker_id: str,
        lease_ttl_seconds: float,
        host: str,
        host_credential_hash: str,
        claim_attestation: dict[str, Any] | None = None,
        expected_deployment_sha: str | None = None,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
    ) -> dict[str, Any] | None:
        queued = [
            job
            for job in self.jobs.values()
            if job["state"] == "queued"
            and not any(
                earlier["thread_id"] == job["thread_id"]
                and earlier["turn_no"] < job["turn_no"]
                and earlier["state"] not in {"succeeded", "failed", "cancelled"}
                for earlier in self.jobs.values()
            )
        ]
        if not queued:
            return None
        job = queued[0]
        # Only a work round spends the budget, and only the first attempt at
        # one: the store charges the round when it is claimed, not when it is
        # queued, so a round that was cancelled never spends anything.
        goal = self.thread_goals.get(str(job["thread_id"]))
        if (
            goal is not None
            and job.get("turn_source") == "goal"
            and job.get("goal_round_kind") == "work"
            and job.get("current_attempt_id") is None
        ):
            goal["rounds_used"] = goal.get("rounds_used", 0) + 1
        job["state"] = "running"
        job["current_attempt_id"] = 100
        self.live_fence = (100, 1)
        self.terminal_readiness[100] = False
        self.attempt_jobs[100] = job["id"]
        return {**job, "attempt_id": 100, "attempt_no": 1, "lease_generation": 1}

    async def heartbeat(
        self, *, attempt_id: int, lease_generation: int, lease_ttl_seconds: float
    ) -> dict[str, Any]:
        if not self._fenced(attempt_id, lease_generation):
            return {"ok": False}
        job = next(job for job in self.jobs.values() if job["current_attempt_id"] == attempt_id)
        return {
            "ok": True,
            "job_id": job["id"],
            "state": job["state"],
            "cancel_requested": job["cancel_requested"],
        }

    async def append_event(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        event_type: str,
        payload: dict[str, Any] | None = None,
        event_seq: int | None = None,
    ) -> int | None:
        if not self._fenced(attempt_id, lease_generation):
            return None
        if event_seq is not None:
            # Mirror the store: a replayed number answers with the stored row.
            for stored in self.events:
                if stored["attempt_id"] == attempt_id and stored.get("client_seq") == event_seq:
                    return stored["id"]
        # By the attempt the claim recorded where there is a record of it. A
        # test that arranges an attempt by hand has none, and falls back to the
        # job naming it — which is what the store's own foreign key means.
        recorded = self.attempt_jobs.get(attempt_id)
        job = (
            self.jobs[recorded]
            if recorded
            else next(job for job in self.jobs.values() if job["current_attempt_id"] == attempt_id)
        )
        event = {
            "id": self._next_event_id,
            "job_id": job["id"],
            "attempt_id": attempt_id,
            "seq": len(self.events) + 1,
            "client_seq": event_seq,
            "event_type": event_type,
            "payload": payload,
            "created_at": None,
        }
        self._next_event_id += 1
        self.events.append(event)
        phase = (payload or {}).get("phase") if event_type == "lifecycle" else None
        if phase == "workspace_ready":
            self.terminal_readiness[attempt_id] = True
        elif phase in {"workspace_preparing", "workspace_finalizing"}:
            self.terminal_readiness[attempt_id] = False
        if event_type == "message" and isinstance((payload or {}).get("text"), str):
            self.messages.append(
                {
                    "id": len(self.messages) + 1,
                    "thread_id": job["thread_id"],
                    "job_id": job["id"],
                    "role": "assistant",
                    "content": payload["text"],
                    "created_at": None,
                }
            )
        return event["id"]

    async def append_events(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        events: list[tuple[str, dict[str, Any] | None, int | None]],
    ) -> AppendedEvents | None:
        # Mirror the store: one fence for the batch, each event as a single append stores it.
        if not self._fenced(attempt_id, lease_generation):
            return None
        fence = {"attempt_id": attempt_id, "lease_generation": lease_generation}
        stored = []
        for event_type, payload, event_seq in events:
            event_id = await self.append_event(
                **fence, event_type=event_type, payload=payload, event_seq=event_seq
            )
            assert event_id is not None
            stored.append(event_id)
        # And the job's Stop flag, which the store reads in the same transaction.
        job = self.jobs[next(event["job_id"] for event in self.events if event["id"] == stored[0])]
        return AppendedEvents(stored, cancel_requested=job["cancel_requested"])

    async def transition(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        from_states: tuple[str, ...],
        to_state: str,
        detail: str | None = None,
        base_sha: str | None = None,
        goal_envelope: Any | None = None,
    ) -> bool:
        job = self.jobs.get(job_id)
        if job is None or not self._fenced(attempt_id, lease_generation):
            return False
        if job["state"] not in from_states:
            return False
        job["state"] = to_state
        # The store writes this in the same transaction as the outcome, so a
        # terminal turn always carries the answer it ended on. There is no tool
        # half any more: the report is the turn's own final message.
        if goal_envelope is not None:
            job["goal_report_parse"] = goal_envelope.parse_result
            job["goal_report_outcome"] = goal_envelope.outcome
            # The model's sentence and the parser's refusal reason are two
            # columns, the way ``transition`` writes them.
            job["goal_report_reason"] = goal_envelope.reason
            job["goal_report_detail"] = goal_envelope.detail
        if to_state in {"succeeded", "failed", "cancelled"}:
            job["terminal_resume_pending"] = False
        job["detail"] = detail
        # Mirrors the store's COALESCE: a worker may fill in a base the job
        # lacked, never overwrite one the owner pinned.
        if base_sha and not job.get("base_sha"):
            job["base_sha"] = base_sha
        return True

    async def release_claim(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int | None = None,
        reason: str = "credential_unavailable",
        retry_after_seconds: float = 0,
    ) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.get("current_attempt_id") != attempt_id:
            return False
        # Mirrors the store's own guard: a turn whose prompt reached the CLI is
        # not releasable, because replaying it runs the instruction twice.
        if job.get("admitted"):
            return False
        self.released.append((job_id, attempt_id, reason))
        job["claim_retry_delay"] = retry_after_seconds
        job["state"] = "queued"
        job["current_attempt_id"] = None
        self.live_fence = None
        return True
