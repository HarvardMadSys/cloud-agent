"""Supervisor-owned live Agent CLI transports inside retained containers.

A transport is keyed by one sandbox membership and survives the runner request that
delivered a turn. This module holds no control-plane client, so a sandbox process can
never inherit the worker credential used to mutate jobs.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import secrets
import shlex
import threading
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import TYPE_CHECKING, Generic, TypeVar

from cloud_agent_host.container.chat_sandbox import (
    CHAT_STATE_DIR,
    CHAT_WORKDIR,
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_models import MEMBER_TMPFS_ROOT, MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import (
    SANDBOX_PATH,
    SandboxError,
    SandboxProcess,
    runtime_bin_dir,
)
from cloud_agent_host.drivers import (
    DialectRuntime,
    DriverError,
    HarnessSession,
    HarnessTurn,
    LaunchContext,
    TurnInput,
    stderr_diagnostic,
)
from cloud_agent_host.github_relay_env import relay_configured
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.kept_logins import sync_kept_login
from cloud_agent_host.launch.environment import EnvironmentFacet
from cloud_agent_host.launch.facet import PrepareContext
from cloud_agent_host.launch.facets import (
    PREPARE_AT_SPAWN,
    PREPARE_BEFORE_LAUNCH,
    facet_differences,
    launch_facets,
    launch_secrets,
)
from cloud_agent_host.launch.github_relay import GitHubRelayFacet
from cloud_agent_host.launch.inference import InferenceFacet
from cloud_agent_host.launch.sandbox_mcp import SandboxMcpFacet
from cloud_agent_host.launch.side_steps import SideSteps
from cloud_agent_host.member_setup.member_homes import (
    NEW_PRIVATE_MEMBER_HOME_PROLOGUE,
    PRIVATE_MEMBER_STATE_ROOTS,
    UNTRUSTED_COLLECTION_EXIT,
    close_member_home_step,
    empty_place_steps,
    member_home,
    member_key,
    member_state_dir,
    member_tmpdir,
    remove_member_homes,
)
from cloud_agent_host.member_setup.member_preparation import (
    MemberPreparation,
    MemberStep,
    run_member_steps,
)
from cloud_agent_host.runtimes import (
    RuntimeMCPConfig,
    connection_base_url,
    get_runtime,
    meter_launch,
)
from cloud_agent_host.runtimes.base import COMPAT_LAUNCHER
from cloud_agent_host.runtimes.codex import member as codex_member
from cloud_agent_host.runtimes.codex.fork_state import CODEX_REBASE_ROLLOUT_PATHS
from cloud_agent_host.runtimes.live import get_driver, member_launch
from cloud_agent_host.session_lifecycle import resident_start_deadline
from cloud_agent_host.subscription_sign_in import member_login_dir, require_signed_in
from cloud_agent_shared.log_context import LogIds
from cloud_agent_shared.model_connections import is_operator_connection_id
from cloud_agent_shared.plugins import validate_sandbox_plugins
from cloud_agent_shared.runtime_catalog import runtime_forks
from cloud_agent_shared.subscriptions import subscription_vendor

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.launch.facet import LaunchFacet
    from cloud_agent_shared.environment import BoundEnvironment
    from cloud_agent_shared.fork_prompt import ForkPrompt
    from cloud_agent_shared.interrupted_runs import NumberedTurns
    from cloud_agent_shared.kept_logins import KeptLogin
    from cloud_agent_shared.sandbox_mcp import SandboxMcpServer

_RuntimeT = TypeVar("_RuntimeT", bound=DialectRuntime)
_FacetT = TypeVar("_FacetT", bound="LaunchFacet")
logger = logging.getLogger("cloud_agent_host.resident_transport")

#: The launch's own process-fixed identity, compared before its facets and the slot after
#: them, in the order a refused reuse reports them.
_IDENTITY_FIELDS = ("thread_id", "runtime_id", "runtime_version", "model", "reasoning_effort")
_SLOT_FIELDS = ("slot_id",)

#: The agent's files in the workspace are read and written while its turn runs, by other UIDs of the
#: sandbox's group: the owner's terminal and views, MCP servers, the browser and Fork siblings.
#: What only the member may read is behind a closed directory, not behind a file's mode.
MEMBER_CLI_UMASK = 0o002

# Outside every provider home, since some CLIs enumerate their whole state root and would
# fail on the unreadable platform directory. In the container's writable layer, so docker
# stop/start preserves it.
PLATFORM_STATE_DIR = "/home/agent/.freeinference-platform"
#: The most a native Fork's journal holds, a Codex one's rollout inventory included.
FORK_JOURNAL_MAX_BYTES = codex_member.INVENTORY_MAX_BYTES + 64 * 1024
#: Seconds for each step of forgetting a Fork: whoever ends one waits for the answer.
_FORGET_S = 5
#: The journal read's exit status for a path that is not a regular file.
_JOURNAL_NOT_A_FILE = 3


def _login_entries(runtime_id: str) -> str:
    """The Fork copy's ``case`` alternatives for a provider home's vendor login.

    A Fork child signs in for itself, so neither the link nor anything at its name is copied.
    """
    vendor = subscription_vendor(runtime_id)
    names = vendor.credential_files if vendor is not None else ()
    return "".join(f"|{shlex.quote(name)}" for name in names)


@dataclass(frozen=True)
class ResidentLaunch:
    """Everything needed to open one member process, excluding its prompt.

    The record the runner sends the sandbox manager (``asdict``). Each platform capability
    reads its fields as one facet (:mod:`cloud_agent_host.launch`).
    """

    thread_id: str
    runtime_id: str
    runtime_version: str | None
    native_session_id: str | None
    model: str
    reasoning_effort: str | None
    # The owner connection's own key, or the relay's placeholder.
    credential: str | None = field(repr=False)
    mcp_server_ids: tuple[str, ...] = ()
    mcp_base_url: str = ""
    mcp_credential: str = field(default="", repr=False)
    # Behind the sandbox's MCP gateway (cloud_agent_host.sandbox_mcp).
    sandbox_mcp_servers: tuple[SandboxMcpServer, ...] = ()
    slot_id: int = 0
    residency_generation: int = 0
    plugins: tuple[dict[str, str], ...] = ()
    # The residency's GitHub relay placeholder (``agh.``): only in this member's
    # environment, never in shared workspace or image config.
    github_credential: str = field(default="", repr=False)
    github_repo: str = ""
    github_repositories: tuple[tuple[str, str], ...] = ()
    # The owner as commit author, and the co-author line for the agent.
    git_author_name: str = ""
    git_author_email: str = ""
    git_coauthor: str = ""
    environment: BoundEnvironment | None = field(default=None, repr=False)
    # The owner's model connection: its exact Base URL, protocol and
    # ``<connection>@<revision>``, which tells a rotated key's process apart.
    inference_base_url: str = ""
    inference_protocol: str = ""
    inference_source: str = ""
    # The CLI's own protocol when the member reaches the connection through its
    # compatibility helper; empty is direct.
    inference_client_protocol: str = ""
    # The helper's loopback token (``ModelConnectionAccess.local_token``): part of reuse
    # identity, so a process never holds a token the turn's redactor does not mask.
    inference_local_token: str = field(default="", repr=False)
    # ``"1"`` on a provided connection: the URL is this host's model relay and
    # ``credential`` the residency's placeholder for it, never a provider key.
    inference_relayed: str = ""
    # ``"1"`` on its owner's own vendor sign-in: the URL is the vendor's own origin, which
    # the CLI is not given, and ``credential`` is empty.
    inference_subscription: str = ""
    # The model's context size in tokens, for a CLI that has to be told it.
    inference_context_length: int | None = None
    # What the deployment keeps of the owner's sign-in, taken into the member's login dir
    # before a new process starts; a live one serves a turn whatever is kept now.
    kept_login: KeptLogin | None = field(default=None, repr=False)
    # Whether the deployment keeps the sign-in. Told apart from ``kept_login``, which is left out
    # after a sign-in in this chat: what the owner reads depends on it.
    keeps_sign_in: bool = False
    # Whether the process only makes a fork, on the connection of the turn forked from. The chat
    # itself may run on another one, so its history stays as it is. Decided on the host.
    only_forks: bool = False

    def __post_init__(self) -> None:
        if not self.thread_id or not self.runtime_id or not self.model:
            raise ValueError("resident launch identity, runtime, and model are required")
        if not (self.inference_source and self.inference_base_url and self.inference_protocol):
            raise ValueError(
                "a resident runs on its owner's model connection: URL, protocol and source"
            )
        if bool(self.inference_client_protocol) != bool(self.inference_local_token):
            raise ValueError("a translated launch, and only one, carries its member's token")
        if self.inference_subscription and (
            self.credential or self.inference_relayed or self.inference_client_protocol
        ):
            raise ValueError("a subscription launch carries no key, relay or translation")
        if self.kept_login is not None and (
            not self.inference_subscription or self.kept_login.runtime != self.runtime_id
        ):
            raise ValueError("a kept sign-in comes only with its own agent's subscription")
        if self.slot_id < 0:
            raise ValueError("resident slot id cannot be negative")
        if self.residency_generation < 0:
            raise ValueError("residency generation cannot be negative")
        object.__setattr__(
            self,
            "plugins",
            tuple(validate_sandbox_plugins(self.runtime_id, self.plugins)),
        )

    @cached_property
    def facets(self) -> tuple[LaunchFacet, ...]:
        """Every capability this launch carries, one facet each, in comparison order."""
        return launch_facets(self)

    def facet(self, kind: type[_FacetT]) -> _FacetT:
        """This launch's facet of ``kind``."""
        return next(facet for facet in self.facets if isinstance(facet, kind))


class ResidentTransport(Generic[_RuntimeT]):
    """A single live native session owned by the host supervisor."""

    def __init__(
        self,
        *,
        launch: ResidentLaunch,
        session: HarnessSession[_RuntimeT],
        end_left_commands: Callable[[], None] | None = None,
        kept_login_failed: bool = False,
    ) -> None:
        self.launch = launch
        #: Whether the owner's kept sign-in could not be compared with, or put in place of, the one
        #: this CLI started on.
        self.kept_login_failed = kept_login_failed
        self.session = session
        self._close_lock = threading.Lock()
        self._closed = False
        self._end_left_commands = end_left_commands
        #: Whether this closed CLI may have left commands that nothing has ended yet.
        self._left_commands = False
        self._ending_commands = threading.Lock()
        #: The member's processes before this CLI's first prompt: the CLI and what it runs on,
        #: and nothing its agent started. ``None`` until a turn has been armed.
        self.resident_processes: tuple[tuple[int, int], ...] | None = None

    @property
    def native_session_id(self) -> str | None:
        """The runtime's observed locator, falling back to the resumed id."""
        observed = getattr(self.session.runtime, "session_id", None)
        return str(observed or self.launch.native_session_id or "").strip() or None

    @property
    def alive(self) -> bool:
        """Whether the underlying resident process still exists."""
        return self.session.process_alive()

    @property
    def retire_after_turn(self) -> bool:
        """Whether native history requires EOF before accepting another user."""
        return self.session.retire_after_turn

    def stderr_text(self) -> str:
        """Return a bounded diagnostic tail without exposing launch secrets."""
        return stderr_diagnostic(self.session.stderr_text(), launch_secrets(self.launch))

    @property
    def exit_code(self) -> int | None:
        """Return the attached process exit code when it has terminated."""
        return self.session.process_exit_code()

    def compatible_with(self, launch: ResidentLaunch) -> bool:
        """Whether a new activation may borrow this exact process.

        The residency's MCP credential does not count: the supervisor checks the residency
        beside this. The connection's source names its credential revision, so an old key
        never serves a new turn.
        """
        return not self.incompatible_fields(launch)

    def incompatible_fields(self, launch: ResidentLaunch) -> tuple[str, ...]:
        """The process-fixed launch fields that keep ``launch`` from borrowing this process.

        Names only: several of the fields are credentials.
        """
        held = self.launch

        def differing(names: tuple[str, ...]) -> tuple[str, ...]:
            return tuple(name for name in names if getattr(held, name) != getattr(launch, name))

        return (
            *differing(_IDENTITY_FIELDS),
            *facet_differences(held.facets, launch.facets),
            *differing(_SLOT_FIELDS),
        )

    def start_turn(
        self,
        *,
        prompt: str,
        prompt_lead: tuple[int, int] = (0, 0),
        model: str,
        reasoning_effort: str | None,
    ) -> HarnessTurn[_RuntimeT]:
        """Send one prompt to this already-open native session."""
        return self.session.start_turn(
            TurnInput(
                prompt=prompt,
                model=model,
                reasoning_effort=reasoning_effort,
                prompt_lead=prompt_lead,
            )
        )

    def reserve(self) -> bool:
        """Whether the process is alive and is kept for a turn about to start."""
        return self.session.reserve()

    def close(self) -> None:
        """Flush/terminate this process generation and its commands, without deleting state.

        A turn's abort and a stop of its group can both close it. The second one waits for the
        first: two kills of one process can make each other fail, and a stop whose close fails
        skips the final archive.

        Never under the supervisor's state lock: ending the commands is an exec in the sandbox.
        """
        try:
            self.close_cli()
        finally:
            self.end_left_commands()

    def close_cli(self) -> None:
        """:meth:`close` without that exec, which the caller owes once it holds no state lock."""
        with self._close_lock:
            if self._closed:
                return
            if self.session.leaves_commands and not self.session.closed:
                self._left_commands = True
            self.session.close()
            self._closed = True

    def end_left_commands(self) -> None:
        """End, once, the commands that the closed CLI's agent left in the background.

        A second caller waits for the first. A failure is logged: the history is flushed all the
        same, and the member's next launch reaps again.
        """
        with self._ending_commands:
            if not self._left_commands or self._end_left_commands is None:
                return
            self._left_commands = False
            try:
                self._end_left_commands()
            except Exception as exc:
                logger.warning(
                    "background commands of a closed CLI could not be ended: %s",
                    exc,
                    extra={
                        "event": "shared_member_left_commands_cleanup_failed",
                        "thread_id": self.launch.thread_id,
                        "resident_slot_id": self.launch.slot_id,
                    },
                )


class ResidentTransportFactory:
    """Open exact-version transports in credential-isolated member slots."""

    def __init__(self, manager: ChatSandboxManager) -> None:
        self._manager = manager

    def open(
        self,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        deadline: float | None = None,
        sign_in_open: bool = False,
    ) -> ResidentTransport[DialectRuntime]:
        """Start and probe a runtime's persistent transport.

        A CLI that has not answered by ``deadline``, on the monotonic clock, is killed;
        without one, a start has the time the runner waits for one. With ``sign_in_open``,
        the sign-in that the chat's owner has open in the Terminal outlives the start.
        """
        with SideSteps() as side:
            return self._open(spec, launch, deadline=deadline, side=side, sign_in_open=sign_in_open)

    def _open(
        self,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        deadline: float | None,
        side: SideSteps,
        sign_in_open: bool,
    ) -> ResidentTransport[DialectRuntime]:
        if deadline is None:
            deadline = resident_start_deadline(plugins=bool(launch.plugins))
        if not launch.credential and not launch.inference_subscription:
            raise DriverError("opening a resident transport requires a residency credential")
        if launch.slot_id >= spec.resident_slot_capacity:
            raise DriverError("resident slot is outside this sandbox's immutable capacity")
        runtime_id = launch.runtime_id
        driver = get_driver(runtime_id)
        state_dir = member_state_dir(launch)
        preparation, member_processes_reaped = self._member_preparation(
            spec, launch, state_dir, sign_in_open=sign_in_open
        )
        sandbox_served = self._prepare_before_launch(spec, launch, side)
        login_failed = threading.Event()
        context = self._launch_context(
            spec,
            launch,
            # A turn on its owner's own sign-in has none: its CLI holds the login.
            credential=launch.credential or "",
            state_dir=state_dir,
            member_processes_reaped=member_processes_reaped,
            preparation=preparation,
            sandbox_served=sandbox_served,
            side=side,
            login_failed=login_failed,
            sign_in_open=sign_in_open,
        )
        if launch.plugins:
            # Every installer finds its slot reaped, its home prepared and an earlier launch's
            # sandbox MCP servers revoked.
            preparation.run()
            side.finish()
            context.base_env.update(
                member_launch(runtime_id).install_plugins(
                    self._manager, spec, launch, state_dir=state_dir, env=context.base_env
                )
            )
        if launch.native_session_id:
            session = driver.launch_resident_live(context, session_id=launch.native_session_id)
        else:
            session = driver.launch_live(context)
        try:
            session.ensure_started(
                model=launch.model, reasoning_effort=launch.reasoning_effort, deadline=deadline
            )
            if not session.process_alive():
                raise DriverError(f"runtime {runtime_id!r} resident process is not alive")
            return ResidentTransport(
                launch=launch,
                session=session,
                end_left_commands=lambda: self._manager.reap_after_member_cli(
                    spec,
                    slot_id=launch.slot_id,
                    user_uid=MEMBER_UID_BASE + launch.slot_id,
                    user_gid=self._manager.backend.gid,
                ),
                kept_login_failed=login_failed.is_set(),
            )
        except Exception as exc:
            # A CLI that listed its sign-in's models and then refused the turn's has no
            # turn to report them: the failure carries them.
            if isinstance(exc, DriverError) and session.listed_models:
                exc.listed_models = session.listed_models
            with contextlib.suppress(Exception):
                session.close()
            raise

    def _member_preparation(
        self, spec: ChatSandboxSpec, launch: ResidentLaunch, state_dir: str, *, sign_in_open: bool
    ) -> tuple[MemberPreparation, bool]:
        """Queue what the member's own UID does before its CLI starts, in that order.

        Returns the queue, run in one exec, and whether it holds the slot's reap.
        """
        uid = MEMBER_UID_BASE + launch.slot_id
        preparation = MemberPreparation(
            self._manager, spec, user_uid=uid, user_gid=self._manager.backend.gid
        )
        steps = member_launch(launch.runtime_id)
        reaped = steps.reaps_before_preparation or bool(launch.plugins)
        if reaped:
            # A failed Fork can release a reserved slot: an old same-UID process must not
            # race the creation of the new private settings.
            self._manager.reap_member_processes(
                spec,
                slot_id=launch.slot_id,
                user_uid=uid,
                user_gid=self._manager.backend.gid,
                login_dir=member_login_dir(launch.slot_id, launch.thread_id),
                batch=preparation,
                sign_in_open=sign_in_open,
            )
        preparation.add(
            close_member_home_step(launch.slot_id),
            user_uid=uid,
            user_gid=self._manager.backend.gid,
        )
        steps.prepare_member(self._manager, spec, launch, preparation)
        if launch.runtime_id in PRIVATE_MEMBER_STATE_ROOTS:
            self._prepare_member_state(spec, launch, state_dir, preparation)
        return preparation, reaped

    def _prepare_member_state(
        self,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        state_dir: str,
        batch: MemberPreparation | None = None,
    ) -> None:
        """Create the member-owned provider home, queued on ``batch`` if given, else now."""
        runtime_id = launch.runtime_id
        step = MemberStep(
            member_launch(runtime_id).member_state_argv(self._manager, launch, state_dir),
            timeout_s=120,
            failure=lambda stderr: DriverError(
                f"{runtime_id} member state could not be prepared: "
                + stderr.decode("utf-8", "replace")[-300:]
            ),
            # A new group's collections, or one whose name a member squatted on before the
            # sandbox user secured it.
            retry_status=UNTRUSTED_COLLECTION_EXIT,
            before_retry=lambda: self._manager.files.ensure_private_member_collections(spec),
        )
        run_member_steps(
            self._manager,
            spec,
            step,
            user_uid=MEMBER_UID_BASE + launch.slot_id,
            user_gid=self._manager.backend.gid,
            batch=batch,
        )

    def _clone_private_member_state(
        self,
        spec: ChatSandboxSpec,
        source_launch: ResidentLaunch,
        target_launch: ResidentLaunch,
    ) -> None:
        """Copy one flushed provider home into the child UID's private home."""
        source_dir = member_state_dir(source_launch)
        target_dir = member_state_dir(target_launch)
        if source_dir == target_dir:
            raise DriverError("native fork target reused the source provider home")
        runtime_id = source_launch.runtime_id
        if runtime_id != target_launch.runtime_id or runtime_id not in PRIVATE_MEMBER_STATE_ROOTS:
            raise DriverError("native fork cannot clone incompatible provider homes")
        # Neither UID can open the other's home: the source archives its own and the child
        # unpacks that stream, never staged where a sibling could read it.
        archive = (
            'set -eu; cd -- "$1"; set --; '
            "for entry in * .[!.]* ..?*; do "
            '  test -e "$entry" || continue; '
            f'  case "$entry" in tmp|.tmp{_login_entries(runtime_id)}) continue;; esac; '
            '  set -- "$@" "./$entry"; '
            "done; "
            'exec tar --create --file=- --files-from=/dev/null "$@"'
        )
        unpack = (
            'set -eu; target="$1"; source="$2"; runtime="$3"; trusted="$4"; '
            + NEW_PRIVATE_MEMBER_HOME_PROLOGUE
            + 'find "$target" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +; '
            'tar --extract --file=- --directory="$target" --no-same-owner '
            "--no-same-permissions; "
            'mkdir -p -- "$target/tmp" "$target/.tmp"; '
            'if [ "$runtime" = codex ]; then '
            'python3 -I - "$target" "$source" <<\'PY\'\n' + CODEX_REBASE_ROLLOUT_PATHS + "\nPY\n"
            "fi; "
            'case "$runtime" in '
            '  opencode|kilo) rm -rf -- "$target/$runtime/state/$runtime/locks";; '
            "esac; "
            ': > "$target/.freeinference-member-state-v1"'
        )

        # A fork may be recovered before the source is ever opened here.
        self._manager.files.ensure_private_member_collections(spec)
        source, target = self._manager.pipe_member_exec(
            spec,
            source_argv=["/bin/sh", "-c", archive, "sh", source_dir],
            source_uid=MEMBER_UID_BASE + source_launch.slot_id,
            target_argv=[
                "/bin/sh",
                "-c",
                unpack,
                "sh",
                target_dir,
                source_dir,
                runtime_id,
                str(self._manager.backend.uid),
            ],
            target_uid=MEMBER_UID_BASE + target_launch.slot_id,
            user_gid=self._manager.backend.gid,
            timeout_s=120,
        )
        for result in (target, source):
            if result.returncode != 0:
                raise DriverError(
                    f"{runtime_id} fork state could not be materialized for the child: "
                    + result.stderr.decode("utf-8", "replace")[-300:]
                )

    def _prepare_before_launch(
        self, spec: ChatSandboxSpec, launch: ResidentLaunch, side: SideSteps
    ) -> bool:
        """Admit the launch's sandbox MCP servers, and begin the other facets' steps on ``side``.

        Returns whether the servers are served, which the CLI's configuration follows.
        """
        context = PrepareContext(self._manager.commands, spec, launch.slot_id)
        served = False
        for kind in PREPARE_BEFORE_LAUNCH:
            facet = launch.facet(kind)
            if isinstance(facet, SandboxMcpFacet) and facet.decides_configuration:
                served = facet.admit(context)
            else:
                side.start(functools.partial(facet.prepare, context))
        return served

    def _prepare_runtime_helpers(self, spec: ChatSandboxSpec, launch: ResidentLaunch) -> None:
        """Run each remaining facet's trusted step before the first spawn."""
        context = PrepareContext(self._manager.commands, spec, launch.slot_id)
        for kind in PREPARE_AT_SPAWN:
            launch.facet(kind).prepare(context)

    def _member_env(self, launch: ResidentLaunch) -> tuple[dict[str, str], str]:
        """The environment one member's CLI starts with, and its inference script.

        Exactly this member's own credentials, nothing another member of the group could read.
        """
        runtime_id = launch.runtime_id
        base_env = dict(self._manager.backend.base_env())
        environment = launch.facet(EnvironmentFacet)
        base_env.update(environment.env())
        base_env.update(
            {
                "HOME": member_home(launch.slot_id),
                "TMPDIR": member_tmpdir(launch.slot_id),
                "PATH": SANDBOX_PATH,
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "safe.directory",
                "GIT_CONFIG_VALUE_0": CHAT_WORKDIR,
            }
        )
        base_env.update(launch.facet(InferenceFacet).env())
        # Only the residency's relay placeholder may authenticate gh and git, and only when
        # this host sends github.com to the relay: GitHub itself rejects it, even for a
        # public repository. Never fall back to a token inherited from the host backend.
        base_env.pop("GH_TOKEN", None)
        base_env.pop("GITHUB_TOKEN", None)
        github = launch.facet(GitHubRelayFacet)
        if github.credential and not relay_configured():
            github = replace(github, credential="")
        base_env.update(github.env())
        # The sandbox user owns the checkout, not the member. Each repository of a project is
        # named, since the image's Git knows no pattern for the folders in one.
        count = int(base_env["GIT_CONFIG_COUNT"])
        for number, (mount_path, _repo) in enumerate(launch.github_repositories, start=count):
            base_env[f"GIT_CONFIG_KEY_{number}"] = "safe.directory"
            base_env[f"GIT_CONFIG_VALUE_{number}"] = f"{CHAT_WORKDIR}/{mount_path}"
        base_env["GIT_CONFIG_COUNT"] = str(count + len(launch.github_repositories))
        if launch.runtime_version:
            base_env["PATH"] = (
                f"{runtime_bin_dir(runtime_id, launch.runtime_version)}:{base_env['PATH']}"
            )
        return base_env, environment.inference_script

    def _take_kept_login(
        self, spec: ChatSandboxSpec, launch: ResidentLaunch, kept: KeptLogin, uid: int
    ) -> bool:
        """Take the owner's kept sign-in into the member's login dir, or drop a forgotten one.

        ``False`` when a step failed, which leaves the chat's own login as it was.
        """
        try:
            action = sync_kept_login(
                self._manager,
                spec,
                kept,
                slot_id=launch.slot_id,
                thread_id=launch.thread_id,
                user_uid=uid,
                user_gid=self._manager.backend.gid,
            )
        except (SandboxError, DriverError, ValueError) as exc:
            logger.warning(
                "kept sign-in was not taken into the chat",
                extra={
                    "event": "shared_member_kept_login_failed",
                    "thread_id": launch.thread_id,
                    "resident_slot_id": launch.slot_id,
                    "error_type": type(exc).__name__,
                },
            )
            return False
        if action is not None:
            logger.info(
                "kept sign-in synced into the chat",
                extra={
                    "event": "shared_member_kept_login_synced",
                    "thread_id": launch.thread_id,
                    "resident_slot_id": launch.slot_id,
                    "action": action,
                },
            )
        return True

    def _launch_context(
        self,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        credential: str,
        state_dir: str | None = None,
        member_processes_reaped: bool = False,
        preparation: MemberPreparation | None = None,
        sandbox_served: bool = False,
        side: SideSteps | None = None,
        login_failed: threading.Event | None = None,
        sign_in_open: bool = False,
    ) -> LaunchContext:
        """Build the launch seam one member's CLI starts through.

        The first spawn runs ``preparation`` with its own steps added. ``sandbox_served``
        says the launch's sandbox MCP servers were admitted and their gateway holds its
        address; the CLI is told of them only then. Every step on ``side`` ends before the
        CLI starts. ``login_failed`` is set when the owner's kept sign-in was not taken.
        """
        uid = MEMBER_UID_BASE + launch.slot_id
        runtime_id = launch.runtime_id
        if preparation is None:
            preparation = MemberPreparation(
                self._manager, spec, user_uid=uid, user_gid=self._manager.backend.gid
            )
        activation_dir = f"{MEMBER_TMPFS_ROOT}/{launch.slot_id}/{runtime_id}"
        base_env, inference_script = self._member_env(launch)
        steps = member_launch(runtime_id)
        instructions = steps.platform_instructions(launch)
        model_base_url = connection_base_url(
            launch.inference_base_url,
            launch.inference_protocol,
            launch.inference_client_protocol,
            metered=launch.facet(InferenceFacet).metered,
            subscription=bool(launch.inference_subscription),
        )

        reaped = False

        def spawn_live(argv: list[str], env: dict[str, str]) -> SandboxProcess:
            nonlocal reaped
            if not reaped:
                # A sandbox manager restart cannot reattach Docker-exec pipes: remove any
                # prior tree of this member's uid before the replacement transport opens.
                if not member_processes_reaped:
                    self._manager.reap_member_processes(
                        spec,
                        slot_id=launch.slot_id,
                        user_uid=uid,
                        user_gid=self._manager.backend.gid,
                        login_dir=member_login_dir(launch.slot_id, launch.thread_id),
                        batch=preparation,
                        sign_in_open=sign_in_open,
                    )
                # After the reap: an earlier CLI must not write to the history meanwhile.
                steps.prepare_history(self._manager, launch, state_dir or "", preparation)
                preparation.run()
                if side is not None:
                    side.finish()
                if inference_script:
                    # An exec of its own, after the reap has run: a process an earlier launch
                    # left as this UID could read it from the exec that reaps.
                    self._manager.write_member_inference_env(
                        spec,
                        inference_script,
                        slot_id=launch.slot_id,
                        user_uid=uid,
                        user_gid=self._manager.backend.gid,
                    )
                self._prepare_runtime_helpers(spec, launch)
                if launch.kept_login is not None:
                    taken = self._take_kept_login(spec, launch, launch.kept_login, uid)
                    if not taken and login_failed is not None:
                        login_failed.set()
                reaped = True
            if launch.inference_subscription:
                # Without a login the CLI would start and fail its first request, or prompt.
                env = require_signed_in(
                    self._manager,
                    spec,
                    runtime_id=runtime_id,
                    binary=get_runtime(runtime_id).binary,
                    env=env,
                    slot_id=launch.slot_id,
                    thread_id=launch.thread_id,
                    user_uid=uid,
                    user_gid=self._manager.backend.gid,
                    kept=launch.keeps_sign_in,
                )
            pidfile = f"{MEMBER_TMPFS_ROOT}/{launch.slot_id}/resident-{secrets.token_hex(16)}.pid"
            argv, env = steps.with_platform_instructions(argv, env, instructions)
            if model_base_url.metered:
                argv, env = meter_launch(argv, env, launch.inference_base_url)
            process = self._manager.spawn(
                spec,
                argv,
                env=env,
                workdir=CHAT_WORKDIR,
                live_input=True,
                user_uid=uid,
                user_gid=self._manager.backend.gid,
                process_pidfile=pidfile,
                umask=MEMBER_CLI_UMASK,
            )
            if tuple(argv[: len(COMPAT_LAUNCHER)]) == COMPAT_LAUNCHER:
                # The launcher forks the member's meter, then becomes the CLI. A census
                # taken before that misses the meter, and the turn's reap then kills it.
                try:
                    self._manager.await_member_launch(
                        spec,
                        pidfile=pidfile,
                        launcher=COMPAT_LAUNCHER[-1],
                        user_uid=uid,
                        user_gid=self._manager.backend.gid,
                    )
                except Exception:
                    with contextlib.suppress(Exception):
                        process.kill()
                    raise
            return process

        mcp_enabled = bool(launch.mcp_server_ids)
        return LaunchContext(
            workdir=CHAT_WORKDIR,
            model_base_url=model_base_url,
            provided=is_operator_connection_id(launch.inference_source.partition("@")[0]),
            credential=credential,
            spawn_live=spawn_live,
            base_env=base_env,
            mcp_config=RuntimeMCPConfig(
                server_ids=launch.mcp_server_ids,
                base_url=launch.mcp_base_url if mcp_enabled else "",
                credential=launch.mcp_credential if mcp_enabled else "",
                # The CLI sends the relay's credential to the gateway's fixed address, so
                # only once this launch's admission and gateway start succeeded.
                sandbox=mcp_enabled and bool(launch.sandbox_mcp_servers) and sandbox_served,
            ),
            state_dir=CHAT_STATE_DIR,
            session_state_dir=state_dir or CHAT_STATE_DIR,
            activation_dir=activation_dir,
            install_tool_hooks=lambda update: self._manager.install_tool_hooks(
                spec,
                {**update, **steps.tool_hook_settings(launch)},
                slot_id=launch.slot_id,
                thread_id=launch.thread_id,
                batch=preparation,
            ),
            member_config_dir=steps.config_dir(launch),
            model_context_length=launch.inference_context_length,
            forks_on=launch.inference_source if launch.only_forks else "",
            platform_instructions=instructions,
            keeps_sign_in=launch.keeps_sign_in,
            member_login_dir=(
                member_login_dir(launch.slot_id, launch.thread_id)
                if launch.inference_subscription
                else None
            ),
            runtime_version=launch.runtime_version,
            secrets=launch_secrets(launch),
            log_ids=LogIds(thread_id=launch.thread_id, sandbox_id=spec.sandbox_id),
        )

    def fork_native(
        self,
        spec: ChatSandboxSpec,
        source: ResidentTransport[DialectRuntime],
        operation_id: str,
        target_launch: ResidentLaunch,
        source_native_turn_no: int,
        numbered: NumberedTurns | None = None,
        prompt: ForkPrompt | None = None,
    ) -> str:
        """Materialize or recover one prompt-free, journaled native fork."""
        source_id = self._check_fork_request(
            source, operation_id, target_launch, source_native_turn_no
        )
        expected = {
            "operation_id": operation_id,
            "sandbox_id": spec.sandbox_id,
            "sandbox_generation": spec.generation,
            "runtime_id": source.launch.runtime_id,
            "runtime_version": source.launch.runtime_version,
            "source_session_id": source_id,
            "source_native_turn_no": source_native_turn_no,
            "target_thread_id": target_launch.thread_id,
            "target_slot_id": target_launch.slot_id,
        }
        runtime_id = source.launch.runtime_id
        existing = self._read_fork_journal(spec, operation_id)
        baseline: set[str] | None
        if existing is not None:
            self._validate_journal(existing, expected)
            if existing.get("state") == "ready":
                child_id = str(existing.get("target_session_id") or "")
                if not child_id or child_id == source_id:
                    raise DriverError("native fork journal has an invalid child id")
                return child_id
            baseline, child_id = self._recover_preparing_fork(spec, source, existing, source_id)
        else:
            # A failure here made no child, so nothing of it is journaled.
            member_launch(runtime_id).prepare_fork(self._manager, spec)
            self._empty_place(spec, target_launch)
            baseline = self._begin_fork_journal(spec, source, operation_id, expected, source_id)
            child_id = ""

        if not child_id:
            child_id = self._make_fork_child(
                spec,
                source,
                operation_id,
                source_id,
                source_native_turn_no,
                numbered,
                prompt,
                baseline,
            )
        if not child_id or child_id == source_id:
            raise DriverError(f"runtime {runtime_id!r} returned an invalid fork child id")
        if baseline is not None and child_id in baseline:
            raise DriverError("Codex native fork reused a pre-existing child session")

        self._settle_forked_state(spec, source, target_launch)
        self._write_fork_journal(
            spec, operation_id, {**expected, "state": "ready", "target_session_id": child_id}
        )
        return child_id

    def forget_fork(self, spec: ChatSandboxSpec, operation_id: str, target_thread_id: str) -> None:
        """Remove what a Fork left for its child in the source's sandbox, where it has no use.

        For one whose child has a sandbox of its own, or that has ended. The journal goes first: it
        promises the child's home to a repeated request.
        """
        if spec.runtime_id not in PRIVATE_MEMBER_STATE_ROOTS:
            return
        path = f"{PLATFORM_STATE_DIR}/session-forks/{self._journal_key(operation_id)}.json"
        removed = self._manager.exec_capture(
            spec,
            ["rm", "-f", "--", path],
            workdir="/",
            timeout_s=_FORGET_S,
            user_uid=self._manager.backend.uid,
            user_gid=self._manager.backend.gid,
        )
        if removed.returncode != 0:
            raise DriverError("native fork journal could not be removed")
        child = member_key(target_thread_id)
        remove_member_homes(self._manager, spec, lambda key: key == child, timeout_s=_FORGET_S)

    def remove_other_homes(self, spec: ChatSandboxSpec, thread_id: str) -> None:
        """Remove the provider homes of other chats that a copied sandbox came with."""
        own = member_key(thread_id)
        remove_member_homes(self._manager, spec, lambda key: key != own, timeout_s=60)

    @staticmethod
    def _check_fork_request(
        source: ResidentTransport[DialectRuntime],
        operation_id: str,
        target_launch: ResidentLaunch,
        source_native_turn_no: int,
    ) -> str:
        """The source's settled session id; refuses an impossible fork before journaling."""
        if not runtime_forks(source.launch.runtime_id):
            raise DriverError(f"runtime {source.launch.runtime_id!r} has no native fork")
        source_id = source.native_session_id
        if not source_id:
            raise DriverError("native fork source has no settled session id")
        if not operation_id:
            raise DriverError("native fork operation id is required")
        if source_native_turn_no < 1:
            raise DriverError("native fork turn must be positive")
        if source.launch.runtime_id != target_launch.runtime_id:
            raise DriverError("native fork cannot change runtime")
        if source.launch.runtime_version != target_launch.runtime_version:
            raise DriverError("native fork cannot change runtime version")
        if source.launch.plugins != target_launch.plugins:
            raise DriverError("native fork cannot change plugins")
        if not target_launch.credential:
            raise DriverError("native fork target needs a residency credential")
        return source_id

    def _recover_preparing_fork(
        self,
        spec: ChatSandboxSpec,
        source: ResidentTransport[DialectRuntime],
        existing: dict[str, object],
        source_id: str,
    ) -> tuple[set[str], str]:
        """Pick up a fork a crash left preparing: its baseline and any child found."""
        return member_launch(source.launch.runtime_id).recover_preparing_fork(
            self._manager, spec, source.launch, journal=existing, source_id=source_id
        )

    def _empty_place(self, spec: ChatSandboxSpec, launch: ResidentLaunch) -> None:
        """Clear the slot a new child takes of the processes and files of the chat before it.

        The supervisor has refused a slot that a member has (:mod:`.supervisor.native_session_fork`).
        """
        uid, gid = MEMBER_UID_BASE + launch.slot_id, self._manager.backend.gid
        place = MemberPreparation(self._manager, spec, user_uid=uid, user_gid=gid)
        self._manager.reap_member_processes(
            spec,
            slot_id=launch.slot_id,
            user_uid=uid,
            user_gid=gid,
            login_dir=member_login_dir(launch.slot_id, launch.thread_id),
            batch=place,
        )
        place.add(*empty_place_steps(launch.slot_id), user_uid=uid, user_gid=gid)
        place.run()

    def _begin_fork_journal(
        self,
        spec: ChatSandboxSpec,
        source: ResidentTransport[DialectRuntime],
        operation_id: str,
        expected: dict[str, object],
        source_id: str,
    ) -> set[str] | None:
        """Journal a new fork as preparing, with the source's children before it if kept."""
        preparing = {**expected, "state": "preparing"}
        baseline = member_launch(source.launch.runtime_id).fork_baseline(
            self._manager, spec, source.launch, source_id=source_id
        )
        if baseline is not None:
            preparing["source_child_session_ids"] = sorted(baseline)
        self._write_fork_journal(spec, operation_id, preparing)
        return baseline

    def _make_fork_child(
        self,
        spec: ChatSandboxSpec,
        source: ResidentTransport[DialectRuntime],
        operation_id: str,
        source_id: str,
        source_native_turn_no: int,
        numbered: NumberedTurns | None,
        prompt: ForkPrompt | None,
        baseline: set[str] | None,
    ) -> str:
        """Have the runtime make the fork's child session and return its id."""
        steps = member_launch(source.launch.runtime_id)

        def ask_session() -> str:
            fork = getattr(source.session, "fork_native", None)
            if fork is None:
                raise DriverError(f"runtime {source.launch.runtime_id!r} has no live native fork")
            return str(
                fork(
                    source_session_id=source_id,
                    operation_id=operation_id,
                    source_native_turn_no=source_native_turn_no,
                    numbered=numbered,
                )
                or ""
            )

        if steps.forks_closed_source:
            source.close()
        return steps.fork_child(
            self._manager,
            spec,
            source.launch,
            ask_session,
            source_id=source_id,
            source_native_turn_no=source_native_turn_no,
            numbered=numbered,
            prompt=prompt,
            baseline=baseline,
        )

    def _settle_forked_state(
        self,
        spec: ChatSandboxSpec,
        source: ResidentTransport[DialectRuntime],
        target_launch: ResidentLaunch,
    ) -> None:
        """Flush, copy and share the files the fork wrote, before the target resumes."""
        runtime_id = source.launch.runtime_id
        steps = member_launch(runtime_id)
        normalization_slot = source.launch.slot_id
        if runtime_id in PRIVATE_MEMBER_STATE_ROOTS:
            # Stop the quiescent source so its state is flushed, publish its workspace
            # writes, and copy its private home into the child's. The supervisor resumes the
            # exact source right after.
            source.close()
            steps.release_fork_source(self._manager, spec, source.launch)
            self._normalize_member_files(spec, source.launch.slot_id)
            self._clone_private_member_state(spec, source.launch, target_launch)
            normalization_slot = target_launch.slot_id
        elif steps.fork_moves_process:
            # Close it, and share the source UID's files with the group.
            source.close()
        self._normalize_member_files(spec, normalization_slot)

    def _normalize_member_files(self, spec: ChatSandboxSpec, slot_id: int) -> None:

        self._manager.files.normalize_member_files(
            spec,
            slot_id=slot_id,
            user_uid=MEMBER_UID_BASE + slot_id,
            user_gid=self._manager.backend.gid,
        )

    @staticmethod
    def _journal_key(operation_id: str) -> str:
        return hashlib.sha256(operation_id.encode("utf-8")).hexdigest()

    def _read_fork_journal(
        self,
        spec: ChatSandboxSpec,
        operation_id: str,
    ) -> dict[str, object] | None:
        path = f"{PLATFORM_STATE_DIR}/session-forks/{self._journal_key(operation_id)}.json"
        # Anything but a regular file at the journal's path is refused unread.
        script = (
            f'test ! -L "$1" || exit {_JOURNAL_NOT_A_FILE}; test -e "$1" || exit 0; '
            f'test -f "$1" || exit {_JOURNAL_NOT_A_FILE}; exec head -c "$2" -- "$1"'
        )
        result = self._manager.exec_capture(
            spec,
            ["/bin/sh", "-c", script, "sh", path, str(FORK_JOURNAL_MAX_BYTES + 1)],
            workdir="/",
            timeout_s=15,
            # The sandbox drops every capability, so root lacks CAP_DAC_OVERRIDE and cannot
            # traverse the state root: read as its owner.
            user_uid=self._manager.backend.uid,
            user_gid=self._manager.backend.gid,
            max_stdout_bytes=FORK_JOURNAL_MAX_BYTES + 1,
        )
        if result.returncode == _JOURNAL_NOT_A_FILE:
            raise DriverError("native fork journal is not a regular file")
        if result.returncode != 0:
            raise DriverError("native fork journal could not be read")
        if not result.stdout:
            return None
        if len(result.stdout) > FORK_JOURNAL_MAX_BYTES:
            raise DriverError("native fork journal is larger than a journal can be")
        try:
            value = load_guest_json(result.stdout.decode("utf-8"))
        except ValueError as exc:
            raise DriverError("native fork journal is corrupt") from exc
        if not isinstance(value, dict):
            raise DriverError("native fork journal has an invalid shape")
        return value

    def _write_fork_journal(
        self,
        spec: ChatSandboxSpec,
        operation_id: str,
        value: dict[str, object],
    ) -> None:
        directory = f"{PLATFORM_STATE_DIR}/session-forks"
        path = f"{directory}/{self._journal_key(operation_id)}.json"
        payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        if len(payload) > FORK_JOURNAL_MAX_BYTES:
            raise DriverError("native fork journal would be larger than a journal can be")
        script = (
            'set -eu; directory="$1"; target="$2"; '
            'umask 077; mkdir -p -- "$directory"; chmod 0700 -- "$directory"; '
            'tmp="$target.tmp.$$"; trap \'rm -f -- "$tmp"\' EXIT; '
            'cat > "$tmp"; chmod 0600 -- "$tmp"; mv -f -- "$tmp" "$target"; '
            "trap - EXIT"
        )
        result = self._manager.exec_capture(
            spec,
            ["/bin/sh", "-c", script, "sh", directory, path],
            workdir="/",
            timeout_s=15,
            input_bytes=payload,
            user_uid=self._manager.backend.uid,
            user_gid=self._manager.backend.gid,
        )
        if result.returncode != 0:
            raise DriverError(
                "native fork journal could not be written: "
                + result.stderr.decode("utf-8", "replace")[:300]
            )

    @staticmethod
    def _validate_journal(
        journal: dict[str, object],
        expected: dict[str, object],
    ) -> None:
        if any(journal.get(key) != value for key, value in expected.items()):
            raise DriverError("native fork journal identity does not match the request")
        if journal.get("state") not in {"preparing", "ready"}:
            raise DriverError("native fork journal has an invalid state")
