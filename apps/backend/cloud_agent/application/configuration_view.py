"""What the configuration is now, and what became of it, as the admin pages read them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from cloud_agent import settings
from cloud_agent.application.audit_view import audit_actor
from cloud_agent.application.configuration import PLACED, setting_of
from cloud_agent.domain.audited_changes import (
    RecordedChange,
    recorded_value,
    start_and_length,
)
from cloud_agent.domain.compute_forms import POOL_PARAMETERS, as_text
from cloud_agent.domain.configuration import NAMED_BY, names
from cloud_agent.schemas.audit import AdminAuditActor
from cloud_agent.schemas.configuration import (
    CutText,
    DeploymentValue,
    DocumentState,
    RecordedSetting,
    ServersUsing,
    SettingChange,
    SettingState,
    SetupState,
    default_now,
)
from cloud_agent.setting_definition import Setting
from cloud_agent_shared.host_settings import HostSetting

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.domain.configuration import (
        CurrentDocument,
        DocumentName,
        RecordedSave,
        ServerReport,
    )

_CONTROL_ADDRESS = "server_setup.control.address"


def document_states(
    documents: Sequence[CurrentDocument], servers: Sequence[ServerReport]
) -> dict[DocumentName, DocumentState]:
    """Every document with the value of each of its settings, saved or not.

    A stored value that cannot be used says so at its setting, and the others are answered.
    """
    states: dict[DocumentName, DocumentState] = {}
    for one in documents:
        # A document whose values are the defaults of another one is read before it.
        states[one.document] = _state(one, servers, states)
    return states


def setup_state(documents: Sequence[CurrentDocument]) -> SetupState:
    """What is not set up. A secret that cannot be decrypted is missing, although it is stored."""
    stored = next((one.values for one in documents if one.document == "application"), {})
    values, _ = settings.saved_values(stored)
    return SetupState.model_validate(settings.setup_status(values))


def _of_the_deployment(setting: Setting) -> DeploymentValue | None:
    """What is used while nothing is saved, where the deployment itself has it."""
    another = "Change it there, or save another one here."
    if settings.has_mounted_secret(setting):
        return DeploymentValue(
            value="From a file", source=f"Set by this deployment's key file. {another}"
        )
    if setting.key == _CONTROL_ADDRESS and (address := settings.named_ssh_address()):
        return DeploymentValue(
            value=address, source=f"Set by this deployment's environment. {another}"
        )
    return None


def _state(
    current: CurrentDocument,
    servers: Sequence[ServerReport],
    before: Mapping[DocumentName, DocumentState],
) -> DocumentState:
    problems = current.problems
    values = {key: value for key, value in current.values.items() if key not in problems}
    if current.document == "application":
        # Its own fallbacks: some refused values stay in use.
        values, problems = settings.saved_values(current.values)
    states = {}
    for (document, key), setting in PLACED.items():
        if document != current.document:
            continue
        reason = current.fixed.get(key)
        if isinstance(setting, Setting) and setting.secret:
            states[key] = SettingState(
                configured=bool(current.values.get(key)),
                deployment=_of_the_deployment(setting),
                read_only=reason,
                problem=problems.get(key),
            )
            continue
        value = as_text(values.get(key, default_now(setting, before)))
        using = _using(key, value, servers) if isinstance(setting, HostSetting) else None
        inherits = isinstance(setting, Setting) and setting.default_from is not None
        states[key] = SettingState(
            value=value,
            follows_default=True if inherits and key not in values else None,
            deployment=_of_the_deployment(setting) if isinstance(setting, Setting) else None,
            read_only=reason,
            problem=problems.get(key),
            servers=using,
        )
    archive = current.document == "sandbox-archive"
    return DocumentState(
        revision=current.revision,
        settings=states,
        servers=_confirmed(current.revision, servers) if archive else None,
    )


def _using(key: str, value: Any, servers: Sequence[ServerReport]) -> ServersUsing:
    own = {one.host: one.own[key] for one in servers if key in one.own}
    others = [one for one in servers if key not in one.own]
    behind = [one.host for one in others if (one.applied or {}).get(key) != value]
    return ServersUsing(
        using=len(others) - len(behind), online=len(servers), not_yet=behind, own=own
    )


def _confirmed(revision: int, servers: Sequence[ServerReport]) -> ServersUsing:
    behind = [one.host for one in servers if one.archive_revision != revision]
    return ServersUsing(using=len(servers) - len(behind), online=len(servers), not_yet=behind)


def value_now(current: CurrentDocument, key: str) -> Any:
    """What a setting is now: of a secret whether it is set, on one server its own value if any."""
    if current.document in NAMED_BY:
        return as_text(current.values.get(key))
    if key == POOL_PARAMETERS:
        # They can hold a credential, so they are recorded like one.
        return bool(current.values.get(key))
    state = _state(current, (), {}).settings[key]
    return state.value if state.configured is None else state.configured


def recorded_changes(saves: Sequence[RecordedSave]) -> list[SettingChange]:
    """Every change of every save, as its record tells it."""
    return [_change(save, change) for save in saves for change in save.changes]


def recorded_settings(
    document: DocumentName, changes: Sequence[RecordedChange]
) -> list[RecordedSetting]:
    """What a save made of each setting it changed, with what of it cannot be undone."""
    return [RecordedSetting(**_told(document, one)) for one in changes]


def setting_history(
    place: tuple[DocumentName, str | None],
    key: str,
    now: Any,
    saves: Sequence[RecordedSave],
    *,
    newest: bool,
    oldest: bool,
) -> list[SettingChange]:
    """The values one setting has had, newest first, with the one in use marked.

    ``saves`` is a page of its records. ``newest`` is the first, where the value in use is, and
    ``oldest`` the last, which ends with the value that was there before.
    """
    setting = setting_of(place[0], key)
    secret = key == POOL_PARAMETERS or (isinstance(setting, Setting) and setting.secret)
    # Without a value of its own a server has that of every server, or its installation's.
    default = False if secret else None if place[0] == "server" else setting and setting.default

    def told(recorded: Any) -> Any:
        return default if recorded is None else recorded

    def without_record(value: Any, origin: Literal["earlier", "unrecorded"]) -> SettingChange:
        change = RecordedChange(key, False, None, value, secret=secret)
        return SettingChange(
            document=place[0],
            **names(*place),
            origin=origin,
            elsewhere=setting.recorded_elsewhere or None if isinstance(setting, Setting) else None,
            in_use=False,
            **_told(place[0], change),
        )

    changes = recorded_changes(saves)
    for change in changes:
        change.in_use = False
    if oldest and saves:
        [first] = saves[-1].changes
        if first.has_previous and told(first.previous) != default:
            changes.append(without_record(first.previous, "earlier"))
    if newest:
        used = recorded_value(told(now))
        if not changes and used != default:
            changes = [without_record(used, "earlier")]
        elif changes and recorded_value(told(saves[0].changes[0].value)) != used:
            changes.insert(0, without_record(used, "unrecorded"))
        if changes:
            changes[0].in_use = True
    return changes


def _change(save: RecordedSave, change: RecordedChange) -> SettingChange:
    return SettingChange(
        document=save.document,
        host=save.host,
        allocation_id=save.allocation_id,
        id=save.id,
        revision=save.revision,
        by=AdminAuditActor(**audit_actor(save.actor)),
        at=save.at,
        note=save.note,
        **_told(save.document, change),
    )


def _told(document: DocumentName, change: RecordedChange) -> dict[str, Any]:
    """The fields of a recorded setting, and why neither value can be saved again."""
    previous_cut, value_cut = _cut(change.previous), _cut(change.value)
    final = _final(document, change, previous_cut)
    if final is None and not change.has_previous:
        final = "The value before was not recorded."
    return {
        "key": change.key,
        "secret": change.secret,
        "previous": _plain(change.previous),
        "previous_cut": previous_cut,
        "value": _plain(change.value),
        "final": final,
        "value_final": _final(document, change, value_cut),
        "value_cut": value_cut,
    }


def _cut(recorded: Any) -> CutText | None:
    found = start_and_length(recorded)
    return found and CutText(start=found[0], length=found[1])


def _plain(value: Any) -> Any:
    return value if value is None or isinstance(value, (str, int, float)) else str(value)


def _final(document: DocumentName, change: RecordedChange, cut: CutText | None) -> str | None:
    """Why a recorded value cannot be saved again."""
    if change.secret:
        return "A secret is not recorded. Enter it again."
    if setting_of(document, change.key) is None:
        return "This release has no such setting."
    return "Only the start of this text was recorded." if cut else None
