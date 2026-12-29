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

from cloud_agent_host.manager_api.routing import serves, streams
from cloud_agent_shared.contract.call import Bytes, Lines

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from pydantic import BaseModel

    from cloud_agent_shared.contract.call import Call

_ANSWERED = "__answered_call__"


class Asked(NamedTuple):
    """One request, as the control plane gives it to the client."""

    #: The chat's workspace, as the path has it.
    workspace_id: str
    request: Any
    in_query: Any = None
    profiling: Mapping[str, Any] | None = None
    #: The path's other values.
    path: Mapping[str, str] = {}


def answers[Method: Callable[..., Any]](call: Call[Any, Any]) -> Callable[[Method], Method]:
    """Have the decorated method answer ``call``, with a dict that its type accepts."""

    def declare(method: Method) -> Method:
        setattr(method, _ANSWERED, call)
        return method

    return declare


class AnswersCalls:
    """The client's ``send`` and ``open_stream``, by the methods that :func:`answers` marks."""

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
        in_query: BaseModel | None = None,
        profiling: Mapping[str, Any] | None = None,
        workspace_id: str,
        **path: str,
    ) -> Any:
        asked = Asked(workspace_id, request, in_query, profiling, path)
        return call.answer.model_validate(await self._method(call)(asked))

    async def open_stream(
        self, call: Call[Any, Any], request: BaseModel, *, workspace_id: str, **path: str
    ) -> Any:
        return await self._method(call)(Asked(workspace_id, request, path=path))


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
