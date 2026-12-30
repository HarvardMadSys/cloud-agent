"""What the configuration is now, and what became of it, as the admin pages read them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent import settings
from cloud_agent.application.configuration import PLACED, is_setting
from cloud_agent.domain.audited_changes import is_cut
from cloud_agent.schemas.configuration import (
    ConfigurationSave,
    DocumentState,
    RecordedSetting,
    ServersUsing,
    SettingState,
)
from cloud_agent.setting_definition import Setting
from cloud_agent_shared.host_settings import HostSetting

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.configuration import (
        CurrentDocument,
        DocumentName,
        RecordedChange,
        RecordedSave,
        ServerReport,
    )


def document_states(
    documents: Sequence[CurrentDocument], servers: Sequence[ServerReport]
) -> dict[DocumentName, DocumentState]:
    """Every document with the value of each of its settings, saved or not.

    A stored value that cannot be used says so at its setting, and the others are answered.
    """
    return {one.document: _state(one, servers) for one in documents}


def _state(current: CurrentDocument, servers: Sequence[ServerReport]) -> DocumentState:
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
                read_only=reason,
                problem=problems.get(key),
            )
            continue
        value = values.get(key, setting.default)
        using = _using(key, value, servers) if isinstance(setting, HostSetting) else None
        states[key] = SettingState(
            value=value, read_only=reason, problem=problems.get(key), servers=using
        )
    archive = current.document == "sandbox-archive"
    return DocumentState(
        revision=current.revision,
        settings=states,
        servers=_confirmed(current.revision, servers) if archive else None,
    )


def _using(key: str, value: Any, servers: Sequence[ServerReport]) -> ServersUsing:
    own = [one.host for one in servers if key in one.own]
    others = [one for one in servers if key not in one.own]
    behind = [one.host for one in others if (one.applied or {}).get(key) != value]
    return ServersUsing(
        using=len(others) - len(behind), online=len(servers), not_yet=behind, own=own
    )


def _confirmed(revision: int, servers: Sequence[ServerReport]) -> ServersUsing:
    behind = [one.host for one in servers if one.archive_revision != revision]
    return ServersUsing(using=len(servers) - len(behind), online=len(servers), not_yet=behind)


def recorded_save(save: RecordedSave) -> ConfigurationSave:
    """A save as its record tells it, with what of it cannot be undone."""
    return ConfigurationSave(
        document=save.document,
        host=save.host,
        id=save.id,
        revision=save.revision,
        by=save.by,
        at=save.at,
        note=save.note,
        changes=[
            RecordedSetting(
                key=one.key,
                secret=one.secret,
                previous=_plain(one.previous),
                value=_plain(one.value),
                final=_final(save.document, one),
            )
            for one in save.changes
        ],
    )


def _plain(value: Any) -> Any:
    return value if value is None or isinstance(value, (str, int, float)) else str(value)


def _final(document: DocumentName, change: RecordedChange) -> str | None:
    """Why the value before a change cannot be saved again."""
    if change.secret:
        return "A secret is not recorded. Enter it again."
    if not is_setting(document, change.key):
        return "This release has no such setting."
    if not change.has_previous:
        return "The value before was not recorded."
    return "Only the start of this text was recorded." if is_cut(change.previous) else None
