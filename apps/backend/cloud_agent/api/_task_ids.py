"""The ids in the paths of tasks and turns.

A task is a conversation (``agent_threads``) and a turn is one of its jobs (``agent_jobs``). A path
under ``/v1/tasks/{task_id}`` takes the task's own id or the id of any of its turns, because the
address of a task's page names a turn. These dependencies turn it into the id a handler works with.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, Path

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import no_such_thread_error
from cloud_agent.domain.ids import JOB_ID_PREFIX, THREAD_ID_PREFIX

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

_TASK_ID = Path(description="The task's id, or the id of any of its turns.")


async def turn_of_task(
    task_id: str = _TASK_ID,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> str:
    """The turn the path names, or the newest turn of the task it names.

    A turn's id is passed on unread: the handler checks whose it is.
    """
    if not task_id.startswith(THREAD_ID_PREFIX):
        return task_id
    turn = await require_store(store).conversation_queries.newest_turn_id(
        thread_id=task_id, user_id=user["user_id"]
    )
    if turn is None:
        raise no_such_thread_error(task_id)
    return turn


async def thread_of_task(
    task_id: str = _TASK_ID,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> str:
    """The conversation the path names, or the one of the turn it names.

    A conversation's id is passed on unread: the handler checks whose it is.
    """
    if not task_id.startswith(JOB_ID_PREFIX):
        return task_id
    thread = await require_store(store).conversation_queries.owned_job_thread_id(
        job_id=task_id, user_id=user["user_id"]
    )
    if thread is None:
        raise no_such_thread_error(task_id)
    return thread


#: ``{task_id}`` in a path, for a handler that works with a turn of the task.
TurnOfTask = Annotated[str, Depends(turn_of_task)]
#: ``{task_id}`` in a path, for a handler that works with the conversation.
ThreadOfTask = Annotated[str, Depends(thread_of_task)]
#: ``{turn_id}`` in a path.
TurnId = Annotated[str, Path(alias="turn_id")]
