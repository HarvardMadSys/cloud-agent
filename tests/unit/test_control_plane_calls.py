"""Each call of the control plane to a host's Sandbox Manager is sent and answered as declared.

``tests/unit/test_call_contract.py`` has the same for the calls of a host's own runner.
"""

from __future__ import annotations

import functools
import json
import traceback
import warnings
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from fastapi.responses import StreamingResponse
from tests.support.control_plane_calls import POINT, SENT
from tests.support.control_plane_wire import ControlPlaneWire
from tests.support.host_calls import app_of
from tests.support.workspace_manager import CHAT, WorkspaceManager

from cloud_agent.application.chat_workspace import ChatWorkspace
from cloud_agent.application.workspace_repositories import WorkspaceRepositories
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_host.refused_call import Refused
from cloud_agent_shared.contract.call import Bytes, NoFields
from cloud_agent_shared.contract.manager_files import OPEN_PATH, SAVE_FILE, WorkspacePathRequest

if TYPE_CHECKING:
    from pydantic import BaseModel

    from cloud_agent_shared.contract.call import Call, Refusal

_READ = [call for call in SENT if call.answer is not Bytes]
#: Each does something else when it is carried out again after what came between.
NOT_REPEATABLE = {SAVE_FILE}


def _names(calls: list[Call[Any, Any]]) -> list[str]:
    return [f"{call.method} {call.path}" for call in calls]


every_call = pytest.mark.parametrize("call", SENT, ids=_names([*SENT]))
every_call_with_an_object = pytest.mark.parametrize("call", _READ, ids=_names(_READ))


@pytest.fixture
def wire(tmp_path, monkeypatch) -> ControlPlaneWire:
    """The client over a manager that answers every call."""
    manager = WorkspaceManager(tmp_path, monkeypatch)
    manager.fill()
    return manager.wire


async def _answered(call: Call[Any, Any], answer: httpx.Response) -> Any:
    """What the client makes of ``answer`` to ``call``."""
    transport = httpx.MockTransport(lambda _request: answer)
    async with httpx.AsyncClient(transport=transport) as http:
        return await SENT[call](
            SandboxManagerClient("http://sandbox_manager", "token", client=http)
        )


@pytest.mark.asyncio
@every_call
async def test_a_request_is_sent_and_answered_as_its_call_says(call, wire):
    await SENT[call](wire.client)

    (exchange,) = wire.exchanges
    values = {"workspace_id": CHAT, "point": POINT}
    path = call.url_path(**{name: values[name] for name in values if f"{{{name}}}" in call.path})
    address = urlsplit(exchange.path)
    assert (exchange.method, address.path) == (call.method, path)
    assert exchange.timeout_s == call.timeout_s
    assert exchange.status == 200
    queried, sent = dict(parse_qsl(address.query)), json.loads(exchange.body or b"{}")
    in_query = call.request if call.method == "GET" else call.in_query
    in_body = NoFields if call.method == "GET" else call.request
    # Nothing is said that the receiver would leave out.
    assert in_query.model_validate(queried).model_fields_set == set(queried)
    assert in_body.model_validate(sent).model_fields_set == set(sent)


@pytest.mark.asyncio
@every_call_with_an_object
async def test_a_repeat_is_answered_as_the_first_request_was(call, wire):
    await SENT[call](wire.client)
    await SENT[call](wire.client)

    first, repeat = wire.exchanges
    assert first.status == 200
    assert (repeat == first) or not call.repeatable


def test_only_these_are_declared_as_not_repeatable():
    assert {call for call in SENT if not call.repeatable} == NOT_REPEATABLE


@pytest.mark.asyncio
@every_call_with_an_object
async def test_a_caller_takes_an_answer_with_a_field_it_does_not_know(call, wire):
    known = await SENT[call](wire.client)
    newer = {**json.loads(wire.last().answer), "added_later": 1}

    assert await _answered(call, httpx.Response(200, json=newer)) == known
    # Nor does a type inside it forbid one.
    assert '"additionalProperties": false' not in json.dumps(call.answer.model_json_schema())


@pytest.mark.asyncio
async def test_a_chat_is_told_only_what_its_host_sent(wire):
    """A field that an older host does not send stays away, as its default would say too much."""
    workspace = ChatWorkspace(CHAT, wire.client, WorkspaceRepositories([], {}, None))

    told = await workspace.ask(OPEN_PATH, WorkspacePathRequest(path="README.md"))

    assert told == json.loads(wire.last().answer)


def _of_no_type(kind: type[BaseModel]) -> dict[str, Any]:
    """A value for each field of ``kind``, of another type than any has."""
    return {name: [["a-value"]] for name in kind.model_fields}


async def _said_of(sending: Any, caplog: Any) -> tuple[SandboxManagerError, str]:
    """The error that ``sending`` raises, and everything that a log could print of it."""
    with warnings.catch_warnings(record=True) as warned:
        warnings.simplefilter("always")
        with pytest.raises(SandboxManagerError) as raised:
            await sending
    said = [*traceback.format_exception(raised.value), *(str(entry.message) for entry in warned)]
    return raised.value, "\n".join([*said, caplog.text])


@pytest.mark.asyncio
@every_call_with_an_object
async def test_an_answer_of_another_type_is_refused_without_quoting_it(call, caplog):
    answer = _of_no_type(call.answer)

    failure, said = await _said_of(_answered(call, httpx.Response(200, json=answer)), caplog)

    assert (failure.status_code, failure.message, failure.answered) == (
        502,
        "The live workspace returned an invalid response.",
        True,
    )
    assert "a-value" not in said
    # The log alone says what was wrong, by the names of the fields.
    (record,) = caplog.records
    assert (record.levelname, record.event) == ("ERROR", "agent_sandbox_manager_answer_invalid")
    assert (record.call, record.address) == (f"{call.method} {call.path}", "sandbox_manager")
    assert record.wrong
    for wrong in record.wrong:
        field, _, expected = wrong.partition(":")
        assert field.split(".")[0] in call.answer.model_fields
        assert expected.endswith(("_type", "_error"))
    assert "a-value" not in str(vars(record))


@pytest.mark.asyncio
async def test_an_answer_that_is_no_json_leaves_a_line_in_the_log(caplog):
    page = httpx.Response(200, text="<html>a-value</html>")

    _failure, said = await _said_of(_answered(OPEN_PATH, page), caplog)

    (record,) = caplog.records
    assert record.wrong == [":json_invalid"]
    assert "a-value" not in said + str(vars(record))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [call for call in _READ if call.method != "GET"],
    ids=_names([call for call in _READ if call.method != "GET"]),
)
async def test_a_body_of_another_type_is_refused_without_quoting_it(call, wire, caplog):
    """The sender does not check what it sends, and the receiver names the field alone."""
    body = call.request.model_construct(**_of_no_type(call.request))
    values = {"workspace_id": CHAT, **({"point": POINT} if "{point}" in call.path else {})}
    in_query = call.in_query.model_construct(path="README.md")

    failure, said = await _said_of(
        wire.client.send(call, body, in_query=in_query, **values), caplog
    )

    assert failure.status_code == 422
    assert "a-value" not in said


@pytest.mark.asyncio
@every_call
async def test_every_refusal_that_a_call_declares_is_named_to_its_caller(call, monkeypatch):
    def refuse(refusal: Refusal) -> Any:
        raise Refused(refusal, "not now")

    assert call.refusals
    for refusal in call.refusals:
        wire = ControlPlaneWire(app_of(call, functools.partial(refuse, refusal)), monkeypatch)
        with pytest.raises(SandboxManagerError) as raised:
            await SENT[call](wire.client)

        assert raised.value.code == refusal.code
        assert raised.value.refused_with(refusal)
        assert (raised.value.status_code, raised.value.message) == (refusal.status, "not now")


@pytest.mark.asyncio
async def test_a_file_arrives_as_the_host_sends_it(monkeypatch):
    (call,) = (call for call in SENT if call.answer is Bytes)
    app = app_of(call, lambda: StreamingResponse(iter([b"\x1f\x8b", b"\x00\xff"])))

    stream = await SENT[call](ControlPlaneWire(app, monkeypatch).client)
    received = b"".join([chunk async for chunk in stream])
    await stream.aclose()

    assert received == b"\x1f\x8b\x00\xff"
