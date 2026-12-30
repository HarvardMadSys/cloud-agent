"""Recording what a restore of a chat's files did."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.file_restores import FileRestoreRow
    from cloud_agent.storage.assembly import Storage

#: What is stored of a host's answer.
_RECORDED = ("error", "before", "returns", "changes", "goes", "left_alone", "unequal", "unkept")


async def record_ended_restore(
    store: Storage, restore_id: str, answer: Mapping[str, Any], *, thread_id: str
) -> FileRestoreRow | None:
    """Record a restore of the files ``thread_id`` uses, once, from the host's ``answer``.

    Its agents are told of it if it changed anything, or may have, having stopped half way.
    """
    return await store.file_restores.finish(
        restore_id=restore_id,
        thread_id=thread_id,
        before_point=answer.get("before"),
        result={name: answer[name] for name in _RECORDED if name in answer},
        told=bool(answer.get("error"))
        or any((answer.get(what) or {}).get("count") for what in ("returns", "changes", "goes")),
    )
