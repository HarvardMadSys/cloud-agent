"""A host that answers with one wrong field, and the table of what its callers then do."""

from __future__ import annotations

import copy
import json
import re
from typing import TYPE_CHECKING, Any, NamedTuple

import httpx
import pytest

from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable, Iterator

    from cloud_agent_shared.contract.call import Call

#: What a host answers that is well. Each has every field of the answer's type.
type Answers = dict[Call[Any, Any], dict[str, Any]]
#: Stands for every field that a caller does not use.
UNUSED = "every-other-field"


class Host:
    """A host behind the real client. It answers as ``good`` says, but for one field."""

    def __init__(self, good: Answers, call: Call[Any, Any] | None = None, wrong: str = "") -> None:
        self.asked: list[Call[Any, Any]] = []
        #: The last part of the path of each request.
        self.named: list[str] = []
        #: What it refuses in place of an answer: the status and the body.
        self.refuses: dict[Call[Any, Any], tuple[int, dict[str, Any]]] = {}
        self.answers = {asked: copy.deepcopy(answer) for asked, answer in good.items()}
        if call is not None:
            spoil(self.answers[call], wrong)

    def client(self) -> SandboxManagerClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))
        return SandboxManagerClient("http://host", "token", client=http)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"ok": True})
        (call,) = [
            call
            for call in self.answers
            if call.method == request.method
            and re.fullmatch(re.sub(r"{\w+}", "[^/]+", call.path), request.url.path)
        ]
        self.asked.append(call)
        self.named.append(request.url.path.rpartition("/")[2])
        status, said = self.refuses.get(call, (200, self.answers[call]))
        return httpx.Response(status, json=said)


def spoil(answer: dict[str, Any], path: str) -> None:
    """Give the field at ``path`` a value that no field has."""
    name, _, rest = path.partition(".")
    if rest:
        inner = answer[name]
        spoil(inner if isinstance(inner, dict) else inner[0], rest)
    else:
        answer[name] = {"wrong": ["type"]}


def fields(answer: dict[str, Any], before: str = "") -> Iterator[str]:
    for name, value in answer.items():
        yield before + name
        inner = value[0] if isinstance(value, list) and value else value
        if isinstance(inner, dict):
            yield from fields(inner, f"{before}{name}.")


class Caller(NamedTuple):
    """One caller, and what comes of a wrong value in each field that it uses."""

    does: Callable[[Host, pytest.MonkeyPatch], Awaitable[Any]]
    call: Call[Any, Any]
    uses: dict[str, Any]


def each(names: str, outcome: Any) -> dict[str, Any]:
    return dict.fromkeys(names.split(), outcome)


def named(value: Any) -> str:
    """The name of a test case."""
    if isinstance(value, Caller):
        return f"{value.does.__name__.strip('_')}-{value.call.path.rpartition('/')[2]}"
    return value


def _unused(caller: Caller, good: Answers) -> list[str]:
    """The fields that ``caller`` does not use, each before the one that it is in."""
    return [field for field in fields(good[caller.call]) if field not in caller.uses][::-1]


def every_wrong_field(callers: Iterable[Caller], good: Answers) -> pytest.MarkDecorator:
    """Runs a test with each caller and each field that it uses, and once with all the others."""
    return pytest.mark.parametrize(
        ("caller", "wrong"),
        [
            (caller, wrong)
            for caller in callers
            for wrong in ([UNUSED] if _unused(caller, good) else []) + [*caller.uses]
        ],
        ids=named,
    )


async def _outcome(caller: Caller, host: Host) -> Any:
    with pytest.MonkeyPatch.context() as patched:
        return await caller.does(host, patched)


async def assert_only_a_used_field_matters(caller: Caller, wrong: str, good: Answers) -> None:
    """With ``wrong`` made wrong, ``caller`` does what its row says, or what it always does."""
    host = Host(good)
    for field in _unused(caller, good) if wrong == UNUSED else [wrong]:
        spoil(host.answers[caller.call], field)
    came = await _outcome(caller, host)
    assert caller.call in host.asked
    if wrong == UNUSED:
        assert came == await _outcome(caller, Host(good))
    else:
        assert came == caller.uses[wrong]


def assert_whole(callers: Iterable[Caller], good: Answers) -> None:
    """Every field of each answer is made wrong, and the rows name no other."""
    for call, answer in good.items():
        assert set(answer) == {
            field.alias or name for name, field in call.answer.model_fields.items()
        }, call.path
        call.answer.model_validate_json(json.dumps(answer))
    for caller in callers:
        assert set(caller.uses) <= set(fields(good[caller.call]))
