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
import pytest_asyncio
from fastapi.responses import StreamingResponse
from tests.support.control_plane_calls import PATH_VALUES, SENT, make_ready
from tests.support.control_plane_wire import ControlPlaneWire
from tests.support.host_calls import app_of
from tests.support.workspace_manager import CHAT, WorkspaceManager

from cloud_agent.application.workspace.chat_workspace import ChatWorkspace
from cloud_agent.application.workspace.workspace_repositories import WorkspaceRepositories
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_host.refused_call import Refused
from cloud_agent_shared.contract.call import Bytes, NoFields, Unread
from cloud_agent_shared.contract.manager_deletion import READ_SANDBOX
from cloud_agent_shared.contract.manager_environment import (
    APPLY_SSH_ACCESS,
    PREPARE_ENVIRONMENT,
    EnvironmentStatus,
    PreparationStep,
    PreparedPhase,
    PreparedSteps,
    StartOutcome,
)
from cloud_agent_shared.contract.manager_files import OPEN_PATH, SAVE_FILE, WorkspacePathRequest
from cloud_agent_shared.contract.manager_host import READ_INVENTORY
from cloud_agent_shared.contract.manager_sessions import ANSWER_QUESTION
from cloud_agent_shared.contract.manager_terminals import (
    CANCEL_SIGN_IN,
    CLOSE_TERMINAL,
    OPEN_TERMINAL,
    START_SIGN_IN,
    TAKE_NEW_SIGN_IN,
    TYPE_INTO_SIGN_IN,
    TYPE_INTO_TERMINAL,
    ActionOutput,
    FinishedSignIn,
    HarvestedSignIn,
    NewSignIn,
    OpenedShell,
    OpenedTerminal,
    SignInScreen,
    StartedAction,
    StartedSignIn,
    TakenSignIn,
    TerminalIds,
    TerminalList,
    TerminalOutput,
)

if TYPE_CHECKING:
    from pydantic import BaseModel

    from cloud_agent_shared.contract.call import Call, Refusal

_READ = [call for call in SENT if call.answer is not Bytes]
_STREAMED = [call for call in SENT if call.answer is Bytes]
#: Each does something else when it is carried out again, or finds that nothing is left to do.
NOT_REPEATABLE = {
    SAVE_FILE,
    PREPARE_ENVIRONMENT,
    APPLY_SSH_ACCESS,
    OPEN_TERMINAL,
    TYPE_INTO_TERMINAL,
    START_SIGN_IN,
    TYPE_INTO_SIGN_IN,
    CANCEL_SIGN_IN,
    TAKE_NEW_SIGN_IN,
    ANSWER_QUESTION,
}


def _names(calls: list[Call[Any, Any]]) -> list[str]:
    return [f"{call.method} {call.path}" for call in calls]


every_call = pytest.mark.parametrize("call", SENT, ids=_names([*SENT]))
#: One for each way that the client words a failure. It handles every call in the same way.
_FEW = [OPEN_PATH, READ_INVENTORY, READ_SANDBOX, TAKE_NEW_SIGN_IN]
a_few_calls = pytest.mark.parametrize("call", _FEW, ids=_names(_FEW))
#: Of a refused list the caller learns only that it was refused.
_TOLD_WHY = [OPEN_PATH, OPEN_TERMINAL, READ_SANDBOX, TAKE_NEW_SIGN_IN]
_REPEATED = [call for call in _READ if call.repeatable]
#: One that has a query as well, and those that carry an owner's secrets or words.
_WITH_A_BODY = [SAVE_FILE, PREPARE_ENVIRONMENT, OPEN_TERMINAL, APPLY_SSH_ACCESS, ANSWER_QUESTION]


@pytest_asyncio.fixture
async def wire(request, tmp_path, monkeypatch) -> ControlPlaneWire:
    """The client over a manager that grants the test's ``call``."""
    manager = WorkspaceManager(tmp_path, monkeypatch)
    manager.fill()
    if (case := getattr(request.node, "callspec", None)) is not None:
        await make_ready(manager, case.params["call"])
    return manager.wire


def _path_values(call: Call[Any, Any]) -> dict[str, str]:
    return {name: value for name, value in PATH_VALUES.items() if f"{{{name}}}" in call.path}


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
    path = call.url_path(**_path_values(call))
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
@pytest.mark.parametrize("call", _REPEATED, ids=_names(_REPEATED))
async def test_a_repeat_is_answered_as_the_first_request_was(call, wire):
    await SENT[call](wire.client)
    await SENT[call](wire.client)

    first, repeat = wire.exchanges
    answers = [json.loads(exchange.answer) for exchange in wire.exchanges]
    if call is CLOSE_TERMINAL:
        # The number of its newest event is gone with the terminal.
        assert [answer.pop("last_seq") for answer in answers] == [1, 0]
    assert answers[0] == answers[1]
    assert repeat._replace(answer=b"") == first._replace(answer=b"")


def test_only_these_are_declared_as_not_repeatable():
    assert {call for call in SENT if not call.repeatable} == NOT_REPEATABLE


@pytest.mark.asyncio
@a_few_calls
async def test_a_caller_takes_an_answer_with_a_field_it_does_not_know(call, wire):
    known = await SENT[call](wire.client)
    newer = {**json.loads(wire.last().answer), "added_later": 1}

    assert await _answered(call, httpx.Response(200, json=newer)) == known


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
@a_few_calls
async def test_an_answer_of_another_type_is_refused_without_quoting_it(call, caplog):
    answer = _of_no_type(call.answer)

    failure, said = await _said_of(_answered(call, httpx.Response(200, json=answer)), caplog)

    sentence = "The live workspace returned an invalid response."
    if call.path.startswith("/shared-sandboxes/"):
        sentence = "The chat's sandbox gave an answer that could not be read. Try again."
    if call is READ_INVENTORY:
        sentence = "The sandbox manager inventory is invalid."
    assert (failure.status_code, failure.message, failure.answered) == (502, sentence, True)
    assert failure.unreadable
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
@pytest.mark.parametrize(
    ("body", "wrong"),
    [("<html>a-value</html>", ":json_invalid"), ('["a-value"]', ":model_type")],
    ids=["no-json", "no-object"],
)
async def test_an_answer_that_is_no_object_says_nothing_of_what_the_host_did(body, wrong, caplog):
    """Something between may have answered in the host's place."""
    failure, said = await _said_of(_answered(OPEN_PATH, httpx.Response(200, text=body)), caplog)

    assert (failure.status_code, failure.unreadable) == (502, False)
    (record,) = caplog.records
    assert record.wrong == [wrong]
    assert "a-value" not in said + str(vars(record))


@pytest.mark.asyncio
@pytest.mark.parametrize("call", _WITH_A_BODY, ids=_names(_WITH_A_BODY))
async def test_a_body_of_another_type_is_refused_without_quoting_it(call, wire, caplog):
    """The sender does not check what it sends, and the receiver names the field alone."""
    body = call.request.model_construct(**_of_no_type(call.request))
    in_query = call.in_query.model_construct(path="README.md")

    failure, said = await _said_of(
        wire.client.send(call, body, in_query=in_query, **_path_values(call)), caplog
    )

    assert failure.status_code == 422
    assert "a-value" not in said


@pytest.mark.asyncio
@pytest.mark.parametrize("call", _TOLD_WHY, ids=_names(_TOLD_WHY))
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
@pytest.mark.parametrize("call", _STREAMED, ids=_names(_STREAMED))
async def test_what_is_streamed_arrives_as_the_host_sends_it(call, monkeypatch):
    app = app_of(call, lambda: StreamingResponse(iter([b"\x1f\x8b", b"\x00\xff"])))

    stream = await SENT[call](ControlPlaneWire(app, monkeypatch).client)
    received = b"".join([chunk async for chunk in stream])
    await stream.aclose()

    assert received == b"\x1f\x8b\x00\xff"


@pytest.mark.asyncio
@pytest.mark.parametrize(("body", "read"), [("{}", True), ('["a-value"]', False), ("", False)])
async def test_a_caller_that_uses_nothing_of_an_answer_still_wants_an_object(body, read):
    """Anything else may be from something between, and the host was perhaps never asked."""
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=body))
    async with httpx.AsyncClient(transport=transport) as http:
        client = SandboxManagerClient("http://sandbox_manager", "token", client=http)
        sending = client.send(
            CLOSE_TERMINAL, NoFields(), reading=Unread, workspace_id=CHAT, terminal_id="term_1"
        )
        if read:
            await sending
        else:
            with pytest.raises(SandboxManagerError, match="invalid response"):
                await sending


#: The types of a part of an answer, with the answer.
_PARTS = [
    (TerminalList, TerminalIds),
    (OpenedTerminal, OpenedShell),
    (OpenedTerminal, StartedAction),
    (TerminalOutput, ActionOutput),
    (StartedSignIn, SignInScreen),
    (HarvestedSignIn, FinishedSignIn),
    (TakenSignIn, NewSignIn),
    (EnvironmentStatus, PreparedSteps),
    (EnvironmentStatus, StartOutcome),
    (PreparationStep, PreparedPhase),
]


@pytest.mark.parametrize(("whole", "part"), _PARTS, ids=lambda model: model.__name__)
def test_a_part_of_an_answer_reads_what_the_whole_says(whole, part):
    """Its fields are the answer's. A type that differs is one that reads less, or is more lenient."""
    differ = set()
    for name, read in part.model_fields.items():
        said = whole.model_fields[name]
        assert read.is_required() == said.is_required()
        assert repr(read.repr) == repr(said.repr)
        if (read.annotation, read.metadata) != (said.annotation, said.metadata):
            differ.add(f"{part.__name__}.{name}")
    assert differ <= {"TerminalIds.terminals", "StartOutcome.steps", "NewSignIn.signed_in_at"}
