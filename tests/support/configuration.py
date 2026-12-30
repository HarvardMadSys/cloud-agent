"""A save of the configuration, for the storage tests that need a setting saved."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.support.audit import BY_ADMIN

from cloud_agent.application.configuration import checked_edits
from cloud_agent.domain.configuration import Edit

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from cloud_agent.domain.configuration import DocumentName
    from cloud_agent.storage.assembly import Storage


async def save_settings(
    store: Storage, document: DocumentName, changes: Mapping[str, Any], *, reviewed: int | None
) -> int:
    """Save ``changes`` as the Settings pages do, and return the document's revision after it."""
    checked, refused = checked_edits([Edit(document, changes, reviewed_revision=reviewed)])
    [saved] = await store.configuration.save(checked, refused=refused, **BY_ADMIN)
    return saved.revision
