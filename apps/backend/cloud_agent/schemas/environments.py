"""What the environment routes answer, as the stores build it.

Each route publishes its model with :func:`described` and still sends the dictionary its store
returns, serialized exactly as before: sending it through the model would reorder its keys and
refuse any it left out. ``extra="forbid"`` makes a test that validates a real answer fail on a key
a model leaves out.

A step a host reported is left free-form: hosts choose its keys.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime  # noqa: TC003 - Pydantic resolves response fields at runtime.
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, RootModel
from pydantic.json_schema import SkipJsonSchema
from pydantic_core import core_schema

# Pydantic resolves response fields at runtime.
from cloud_agent_shared.environment import EnvironmentAction, Phase  # noqa: TC001

RunState = Literal["queued", "running", "succeeded", "failed", "cancelled"]
VariableSource = Literal["global", "environment"]
#: A key that may be left out but is never null.
Absent = SkipJsonSchema[None]


if TYPE_CHECKING:
    from pydantic import GetJsonSchemaHandler
    from pydantic.json_schema import JsonSchemaValue


@dataclass(frozen=True)
class _DescribedAs:
    """Gives a dictionary the JSON schema of ``model``, changing nothing else about it."""

    model: type[BaseModel]

    def __get_pydantic_json_schema__(
        self, _schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        model = self.model.__pydantic_core_schema__
        assert model["type"] == "model"
        # A reference, so that the model is published once among the schemas.
        return handler(
            core_schema.definitions_schema(
                core_schema.definition_reference_schema(model["ref"]), [model]
            )
        )


class EnvironmentPreparationReceipt(RootModel[dict[str, Any]]):
    """What the workspace host answers a preparation with."""


def described(model: type[BaseModel]) -> Any:
    """A route's ``response_model``: ``model`` in the schema, a plain dictionary on the wire."""
    return Annotated[dict[str, Any], _DescribedAs(model)]


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EnvironmentTeamView(_View):
    """The team an environment belongs to."""

    id: str
    name: str


class SavedVariableView(_View):
    """A saved variable; a Secret's value is never sent."""

    name: str
    secret: bool
    phase: Phase
    value: str | None
    is_set: bool
    updated_at: datetime


class RuntimeVariableView(_View):
    """A workspace's variable, and which configuration it came from."""

    name: str
    secret: bool
    phase: Phase
    source: VariableSource | None
    value: str | None


class BoundVariableView(RuntimeVariableView):
    """A variable of the version a workspace was prepared with."""

    is_set: bool


class _ScriptsView(_View):
    name: str
    revision: int
    setup_script: str
    start_script: str
    verify_script: str
    #: Absent from a version saved before snapshots had it.
    update_script: str = ""
    actions: list[EnvironmentAction]


class EnvironmentView(_ScriptsView):
    """A saved environment, or the owner's saved global variables (no ``repo``)."""

    id: str
    repo: str | None
    team: EnvironmentTeamView | None
    can_edit: bool
    archived: bool
    updated_at: datetime
    variables: list[SavedVariableView]


class GlobalEnvironmentView(_ScriptsView):
    """The owner's global variables; ``id`` is null and the saved fields absent until saved."""

    id: str | None
    repo: None
    team: EnvironmentTeamView | None = None
    can_edit: bool | Absent = None
    archived: bool | Absent = None
    updated_at: datetime | Absent = None
    variables: list[SavedVariableView]


class LatestEnvironmentTest(_View):
    """The latest test of an environment."""

    id: str
    state: RunState
    image_digest: str | None
    base_sha: str
    finished_at: datetime | None
    revision: int
    global_revision: int


class EnvironmentSnapshotSummary(_View):
    """The installation snapshot new tasks of an environment would start from."""

    id: str
    state: Literal["queued", "building", "ready", "failed"]
    created_at: datetime
    ready_at: datetime | None
    last_used_at: datetime | None
    size_bytes: int | None
    detail: str | None


class EnvironmentListEntry(EnvironmentView):
    """An environment in the list, with its repository default and latest test."""

    is_default: bool
    default_revision: int
    latest_test: LatestEnvironmentTest | None
    #: Null while snapshots are off or none fits its current installation.
    snapshot: EnvironmentSnapshotSummary | None


class EnvironmentList(_View):
    """The owner's environments and global variables."""

    environments: list[EnvironmentListEntry]
    globals: GlobalEnvironmentView
    snapshots_enabled: bool


class EnvironmentVersionChange(_View):
    """What one version changed: a variable edit, a copy, or a restore."""

    operation: Literal["keep", "replace", "remove", "copy", "restore"]
    name: str | Absent = None
    secret: bool | Absent = None
    phase: Phase | Absent = None
    source_revision: int | Absent = None


class EnvironmentVersion(EnvironmentView):
    """One saved version, newest first."""

    changes: list[EnvironmentVersionChange]
    created_at: datetime


class EnvironmentVersions(_View):
    """A page of an environment's versions."""

    versions: list[EnvironmentVersion]


class SnapshotQueued(_View):
    """The snapshot build queued, and the commit it installs."""

    snapshot_id: str
    base_sha: str


class EnvironmentDefault(_View):
    """A repository's default environment; a null ``environment_id`` is the platform base."""

    user_id: str
    repo: str
    environment_id: str | None
    revision: int


class EnvironmentImportVariable(_View):
    """One variable an import would save, without its value."""

    name: str
    secret: bool
    secret_allowed: bool
    phase: Phase
    operation: Literal["add", "replace"]


class EnvironmentImportPreview(_View):
    """What an import would save, and the versions it was made against."""

    revision: int
    global_revision: int
    variables: list[EnvironmentImportVariable]


class ScriptSuggestion(_View):
    """An installation command for a lockfile at the repository's top level."""

    file: str
    script: str


class ScriptSuggestions(_View):
    """The commit read and the commands its lockfiles suggest."""

    commit: str
    suggestions: list[ScriptSuggestion]


class EnvironmentRunView(_View):
    """An environment test or snapshot build."""

    id: str
    user_id: str
    repo: str
    base_sha: str
    binding_id: str
    execution_profile: Literal["trusted-v1", "untrusted-kata-v1"]
    state: RunState
    host: str | None
    lease_generation: int
    lease_expires_at: datetime | None
    cleanup_complete: bool
    cancel_requested: bool
    image_digest: str | None
    steps: list[dict[str, Any]]
    detail: str | None
    created_at: datetime
    started_at: datetime | None
    updated_at: datetime
    finished_at: datetime | None
    purpose: Literal["test", "prebuild"]
    snapshot_id: str | None


class EnvironmentActionRunView(_View):
    """A run of a saved command in a workspace."""

    id: str
    user_id: str
    thread_id: str
    binding_id: str
    action_id: str
    idempotency_key: str
    terminal_id: str | None
    state: str
    exit_code: int | None
    output: str
    created_at: datetime
    updated_at: datetime
    #: The thread's latest turn; absent from the answer that started the run.
    job_id: str | None = None


class WorkspaceActionRun(_View):
    """A saved command's latest run in a workspace, without its output."""

    id: str
    action_id: str
    state: str
    terminal_id: str | None
    exit_code: int | None
    output: Literal[""]


class WorkspaceEnvironmentView(_View):
    """The versions a workspace was prepared with, and how its preparation went."""

    binding_id: str
    environment_id: str | None
    environment_name: str | None
    team: EnvironmentTeamView | None
    revision: int
    global_revision: int
    runtime_revision: int
    required: bool
    environment_archived: bool
    has_new_version: bool
    skip_start: bool
    setup_fingerprint: str
    setup_script: str
    start_script: str
    verify_script: str
    update_script: str
    actions: list[EnvironmentAction]
    variables: list[BoundVariableView]
    #: Null until runtime variables are refreshed.
    runtime_variables: list[RuntimeVariableView] | None
    action_runs: list[WorkspaceActionRun]
    steps: list[dict[str, Any]]


class RuntimeRefreshed(_View):
    """The runtime selection's new revision."""

    runtime_revision: int


class StartSkipped(_View):
    """The next turn starts without the failed start script."""

    skip_start_next_turn: bool
