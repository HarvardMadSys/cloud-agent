"""Stand-ins for the two sides of a call to a host's Sandbox Manager.

:class:`AnswersCalls` is one for the control plane's client. A test's class has one method for each call that its host answers::

    class Host(AnswersCalls):
        @answers(OPEN_PATH)
        async def files(self, asked: Asked) -> dict[str, Any]:
            return {"path": asked.request.path, "kind": "directory"}
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from fastapi import FastAPI

from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.manager_api.routing import serves, streams
from cloud_agent_shared.contract.call import Bytes, Lines
from cloud_agent_shared.contract.manager_sessions import REGISTER_GROUP

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from pydantic import BaseModel

    from cloud_agent_shared.contract.call import Call

_ANSWERED = "__answered_call__"


def terminal(**changed: Any) -> dict[str, Any]:
    """What a host says of a terminal."""
    state = {"id": "term_1", "shell": "sh", "state": "running", "cwd": "/workspace"}
    return {**state, "rows": 24, "cols": 80, "last_seq": 0, **changed}


def member_state(**changed: Any) -> dict[str, Any]:
    """What a host says of a sandbox that is stopped and idle."""
    state = {
        **{"thread_id": "athr_one", "origin_thread_id": "athr_one", "sandbox_id": "asbx_one"},
        **{"generation": 1, "container_id": "container-one", "container_name": "chat-one"},
        **{"docker_status": "stopped", "running": False, "group_busy": False, "busy": False},
        **{"terminal_count": 0, "operation_count": 0, "snapshotting": False},
        **{"activation_generation": 1, "process_generation": 1, "residency_generation": 1},
        **{"resident_state": "stopped", "resident_slot_id": 0, "last_settled_job_id": None},
        **{"native_session_id": None, "idle_deadline_monotonic": None, "context_status": "live"},
        **{"resident_action": "none", "lifecycle_pending": False, "archive_request_id": None},
    }
    assert changed.keys() <= state.keys()
    return {**state, **changed}


def listed_sandbox(**changed: Any) -> dict[str, Any]:
    """The same of a sandbox in the list of all that the host holds."""
    of_the_group = {"members": [], "incidents": [], "resource_usage": None, "checkpoint": None}
    return {**member_state(**changed), **of_the_group}


#: What a host allows of a chat's terminals.
TERMINAL_LIMITS = {"max_sessions": 4, "max_input_bytes": 65536}


#: What the client raises for an answer in which a field that its caller uses is wrong.
UNREADABLE = SandboxManagerError(502, "The answer could not be read.", unreadable=True)


class Asked(NamedTuple):
    """One request, as the control plane gives it to the client."""

    #: The chat's workspace, as the path has it. Empty for a request about none.
    workspace_id: str
    request: Any
    in_query: Any = None
    profiling: Mapping[str, Any] | None = None
    #: The path's other values.
    path: Mapping[str, str] = {}
    #: The time that the caller allows, if it is not the call's own.
    timeout: float | None = None


def answers[Method: Callable[..., Any]](call: Call[Any, Any]) -> Callable[[Method], Method]:
    """Have the decorated method answer ``call``, with a dict that its type accepts."""

    def declare(method: Method) -> Method:
        setattr(method, _ANSWERED, call)
        return method

    return declare


class AnswersCalls:
    """The client's ``send`` and ``open_stream``, by the methods that :func:`answers` marks."""

    async def require_reachable(self) -> None:
        """The host answers its health check."""

    @answers(REGISTER_GROUP)
    async def register(self, asked: Asked) -> dict[str, Any]:
        """The host is told of a chat's group before most requests about the chat."""
        group = asked.request
        return {"ok": True, "sandbox_id": group.sandbox_id, "member_count": len(group.members)}

    def _method(self, call: Call[Any, Any]) -> Callable[..., Any]:
        for kind in type(self).__mro__:
            for name, member in vars(kind).items():
                if getattr(member, _ANSWERED, None) is call:
                    method: Callable[..., Any] = getattr(self, name)
                    return method
        raise AssertionError(f"this stand-in does not answer {call.method} {call.path}")

    async def send(
        self,
        call: Call[Any, Any],
        request: BaseModel,
        *,
        reading: type[BaseModel] | None = None,
        in_query: BaseModel | None = None,
        profiling: Mapping[str, Any] | None = None,
        timeout: float | None = None,
        workspace_id: str = "",
        **path: str,
    ) -> Any:
        asked = Asked(workspace_id, request, in_query, profiling, path, timeout)
        return (reading or call.answer).model_validate(await self._method(call)(asked))

    async def open_stream(
        self,
        call: Call[Any, Any],
        request: BaseModel,
        *,
        profiling: Mapping[str, Any] | None = None,
        workspace_id: str = "",
        **path: str,
    ) -> Any:
        return await self._method(call)(
            Asked(workspace_id, request, profiling=profiling, path=path)
        )


class HostOf(AnswersCalls):
    """A client whose host answers each call of ``answers`` with what its value returns.

    A value is an ``AsyncMock`` as a rule, which keeps what it was asked.
    """

    def __init__(self, answers: Mapping[Call[Any, Any], Callable[[Asked], Any]]) -> None:
        self._answers = answers

    def _method(self, call: Call[Any, Any]) -> Callable[..., Any]:
        return self._answers.get(call) or super()._method(call)


def app_of(call: Call[Any, Any], answer: Callable[[], Any]) -> FastAPI:
    """An app whose route of ``call`` takes any request and answers with what ``answer`` returns."""

    async def endpoint() -> Any:
        return answer()

    declared = streams if call.answer in (Lines, Bytes) else serves
    app = FastAPI()
    app.add_api_route(
        call.path, declared(call)(endpoint), methods=[call.method], response_model=None
    )
    return app
