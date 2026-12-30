"""The ids a log line gets from the work that causes it."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_shared import log_context
from cloud_agent_shared.log_context import (
    LOG_CONTEXT_HEADER,
    RequestLogContext,
    add,
    bind,
    bind_process,
    carry,
    read_header,
    request_headers,
    well_formed,
)
from cloud_agent_shared.logging_utils import JsonLogFormatter

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: The largest id the database gives an attempt.
_LARGEST = 2**63 - 1


@contextmanager
def _logger(name: str = "test_log_context") -> Iterator[tuple[logging.Logger, Callable[[], Any]]]:
    """A logger with the filter on its handler, and what reads its lines' ids."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    handler.addFilter(log_context.add_to_line)
    logger = logging.getLogger(name)
    handlers, propagate, level = logger.handlers[:], logger.propagate, logger.level
    logger.handlers, logger.propagate = [handler], False
    logger.setLevel(logging.INFO)

    def ids() -> list[dict[str, Any]]:
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        return [
            {name: line[name] for name in log_context.LogIds.__annotations__ if name in line}
            for line in lines
        ]

    try:
        yield logger, ids
    finally:
        logger.handlers, logger.propagate = handlers, propagate
        logger.setLevel(level)


async def _requested(route: Callable[[], None], kind: str = "http") -> None:
    """Run ``route`` as one request behind the middleware, in a task of its own."""

    async def app(_scope: Any, _receive: Any, _send: Any) -> None:
        route()

    async def request() -> None:
        await RequestLogContext(app)({"type": kind}, None, None)  # type: ignore[arg-type]

    await asyncio.create_task(request())


def test_a_block_gives_its_lines_ids_and_takes_them_back() -> None:
    with _logger() as (logger, ids):
        with bind(job_id="ajob_1", attempt_id=3):
            logger.info("in")
            with bind(job_id="ajob_1", sandbox_id="asbx_1"):
                logger.info("deeper")
            logger.info("in again")
        with pytest.raises(ValueError, match="x"), bind(thread_id="athr_1"):
            raise ValueError("x")
        logger.info("out")
    assert ids() == [
        {"job_id": "ajob_1", "attempt_id": 3},
        {"job_id": "ajob_1", "attempt_id": 3, "sandbox_id": "asbx_1"},
        {"job_id": "ajob_1", "attempt_id": 3},
        {},
    ]


def test_the_lines_own_id_wins_then_the_contexts_then_the_processes() -> None:
    bind_process(job_id="ajob_process")
    with _logger() as (logger, ids):
        logger.info("the process's")
        with bind(job_id="ajob_context"):
            logger.info("the context's")
            logger.info("the line's", extra={"job_id": "ajob_line"})
    assert ids() == [
        {"job_id": "ajob_process"},
        {"job_id": "ajob_context"},
        {"job_id": "ajob_line"},
    ]


#: The ids held, some given after them, and what a line then has.
_JOINED = [
    pytest.param(
        {"job_id": "ajob_B"}, {"job_id": "ajob_B"}, id="another-job-has-none-of-the-others"
    ),
    pytest.param(
        {"job_id": "ajob_B", "thread_id": "athr_A"},
        {"job_id": "ajob_B", "thread_id": "athr_A"},
        id="one-given-again-stays",
    ),
    pytest.param({"attempt_id": 4}, {"attempt_id": 4}, id="another-attempt"),
    pytest.param(
        {"sandbox_id": "asbx_A"},
        {"job_id": "ajob_A", "attempt_id": 3, "thread_id": "athr_A", "sandbox_id": "asbx_A"},
        id="one-not-held-drops-nothing",
    ),
    pytest.param(
        {"job_id": "ajob_A", "sandbox_id": "asbx_A"},
        {"job_id": "ajob_A", "attempt_id": 3, "thread_id": "athr_A", "sandbox_id": "asbx_A"},
        id="the-same-one-drops-nothing",
    ),
]
_HELD: Any = {"job_id": "ajob_A", "attempt_id": 3, "thread_id": "athr_A"}


@pytest.mark.parametrize(("given", "expected"), _JOINED)
async def test_ids_of_two_pieces_of_work_never_mix(given: Any, expected: dict[str, Any]) -> None:
    """In each place where ids are joined."""
    with _logger() as (logger, ids):
        with bind(**_HELD):
            with bind(**given):
                logger.info("bind")
            logger.info("the line's own", extra=given)

        def route() -> None:
            add(**_HELD)
            add(**given)
            logger.info("add")

        await _requested(route)
        bind_process(**_HELD)
        with bind(**given):
            logger.info("the process's and the context's")
        logger.info("the process's and the line's own", extra=given)
        bind_process(**given)
        logger.info("bind_process")
    assert ids() == [expected] * 6


def test_a_lines_own_id_of_another_form_is_compared_as_it_is_written() -> None:
    """A line may name an attempt as text, or by something that is no id of ours."""
    with _logger() as (logger, ids), bind(**_HELD):
        logger.info("the same", extra={"attempt_id": "3"})
        logger.info("another", extra={"job_id": "job B"})
    assert ids() == [{**_HELD, "attempt_id": "3"}, {"job_id": "job B"}]


def test_none_adds_nothing_and_hides_nothing() -> None:
    bind_process(sandbox_id="asbx_process")
    with _logger() as (logger, ids), bind(job_id="ajob_1"), bind(job_id=None, sandbox_id=None):
        logger.info("line", extra={"job_id": None})
    assert ids() == [{"job_id": "ajob_1", "sandbox_id": "asbx_process"}]


def test_only_an_id_of_its_own_form_is_well_formed() -> None:
    cases = [
        ("job_id", "a", True),
        ("job_id", "aZ09_-", True),
        ("thread_id", "a" * 128, True),
        ("thread_id", "a" * 129, False),
        ("job_id", "", False),
        ("job_id", "ajob 1", False),
        ("job_id", "ajob_1\n", False),
        ("job_id", "ajob_é", False),
        ("job_id", "ajob_1 thread_id=athr_2", False),
        ("sandbox_id", 7, False),
        ("attempt_id", 1, True),
        ("attempt_id", 2**63 - 1, True),
        ("attempt_id", 2**63, False),
        ("attempt_id", 0, False),
        ("attempt_id", -1, False),
        ("attempt_id", True, False),
        ("attempt_id", "3", False),
        ("attempt_id", 3.0, False),
        ("owner_id", "someone", False),
    ]
    assert [(name, value, well_formed(name, value)) for name, value, _ in cases] == cases


@pytest.mark.parametrize(("name", "value"), [("job_id", "ajob 1"), ("owner_id", "someone")])
async def test_an_id_that_breaks_the_rule_is_dropped(name: str, value: Any) -> None:
    """And only it: the others given with it stay, and so does the one held before."""
    given = {name: value, "sandbox_id": "kept"}
    with _logger() as (logger, ids):
        with bind(**given):  # type: ignore[misc]
            logger.info("bound")

        def route() -> None:
            add(**given)  # type: ignore[misc]
            logger.info("added")

        await _requested(route)
        bind_process(**given)  # type: ignore[misc]
        logger.info("the process's")
    assert ids() == [{"sandbox_id": "kept"}] * 3


def test_an_id_that_breaks_the_rule_leaves_the_one_held() -> None:
    with _logger() as (logger, ids), bind(job_id="ajob_1"), bind(job_id="not an id"):
        logger.info("line")
    assert ids() == [{"job_id": "ajob_1"}]


@pytest.mark.parametrize("kind", ["http", "websocket"])
async def test_an_added_id_stays_for_the_rest_of_its_request(kind: str) -> None:
    with _logger() as (logger, ids):

        def route() -> None:
            logger.info("before")
            add(job_id="ajob_1")
            add(attempt_id=3)
            logger.info("after")

        await _requested(route, kind)
        await _requested(lambda: logger.info("the next request"))
    assert ids() == [{}, {"job_id": "ajob_1", "attempt_id": 3}, {}]


async def test_an_id_added_inside_a_block_ends_with_the_block() -> None:
    with _logger() as (logger, ids):

        def route() -> None:
            with bind(job_id="ajob_1"):
                add(attempt_id=3)
                logger.info("in")
            logger.info("out")

        await _requested(route)
    assert ids() == [{"job_id": "ajob_1", "attempt_id": 3}, {}]


async def test_add_does_nothing_outside_a_request() -> None:
    """On a pooled thread, or in a loop started with the application, it would stay."""
    with _logger() as (logger, ids):
        add(job_id="ajob_1")
        logger.info("no request")

        def starts() -> None:
            add(job_id="ajob_2")
            logger.info("as the application starts")

        await _requested(starts, "lifespan")
        with bind(thread_id="athr_1"):
            add(job_id="ajob_3")
            logger.info("in a loop's block")
    assert ids() == [{}, {}, {"thread_id": "athr_1"}]


async def test_a_request_does_not_inherit_ids() -> None:
    """uvicorn starts a pipelined request in the context of the one before it."""
    with _logger() as (logger, ids), bind(job_id="ajob_before"):
        await _requested(lambda: logger.info("the request"))
    assert ids() == [{}]


async def test_a_task_and_to_thread_take_the_ids_along_and_a_pool_does_not() -> None:
    with _logger() as (logger, ids), ThreadPoolExecutor(1) as pool:

        async def child() -> None:
            logger.info("a task")

        with bind(job_id="ajob_1"):
            await asyncio.create_task(child())
            await asyncio.to_thread(logger.info, "to_thread")
            pool.submit(logger.info, "submitted").result()
            pool.submit(carry(logger.info), "carried").result()
    assert ids() == [{"job_id": "ajob_1"}, {"job_id": "ajob_1"}, {}, {"job_id": "ajob_1"}]


def test_a_carried_function_runs_many_times_at_once_and_gives_the_threads_ids_back() -> None:
    at_once = 4
    together = threading.Barrier(at_once, timeout=10)
    own = threading.local()

    def on_a_thread_with_ids(work: Callable[[int], int], number: int) -> int:
        with bind(thread_id=f"athr_{number}"):
            own.number = number
            answer = work(number)
            logger.info("after")
        return answer

    with _logger() as (logger, ids), ThreadPoolExecutor(at_once) as pool:

        def work(number: int) -> int:
            """The number doubled."""
            together.wait()
            logger.info("carried")
            together.wait()
            return number * 2

        with bind(job_id="ajob_1"):
            carried = carry(work)
        answers = list(pool.map(on_a_thread_with_ids, [carried] * at_once, range(at_once)))
    assert answers == [0, 2, 4, 6]
    assert carried.__doc__ == "The number doubled."
    assert ids()[:at_once] == [{"job_id": "ajob_1"}] * at_once
    assert sorted(line["thread_id"] for line in ids()[at_once:]) == [
        f"athr_{number}" for number in range(at_once)
    ]


async def test_what_a_request_carries_to_a_thread_can_add_for_that_run_alone() -> None:
    with _logger() as (logger, ids), ThreadPoolExecutor(1) as pool:

        def work() -> None:
            add(job_id="ajob_1")
            logger.info("carried")

        def route() -> None:
            pool.submit(carry(work)).result()
            logger.info("in the route")

        await _requested(route)
        pool.submit(logger.info, "the thread's next work").result()
    assert ids() == [{"job_id": "ajob_1"}, {}, {}]


def test_a_processes_ids_reach_every_thread_and_can_be_added_to() -> None:
    with _logger() as (logger, ids):
        bind_process(job_id="ajob_1", attempt_id=3)
        bind_process(sandbox_id="asbx_1", job_id=None)
        thread = threading.Thread(target=logger.info, args=("a thread",))
        thread.start()
        thread.join()
    assert ids() == [{"job_id": "ajob_1", "attempt_id": 3, "sandbox_id": "asbx_1"}]


def test_the_header_gives_another_process_the_ids_held_now() -> None:
    assert request_headers() == {}
    bind_process(job_id="ajob_1", attempt_id=_LARGEST, thread_id="athr_1")
    with bind(sandbox_id="asbx_1"):
        [(name, value)] = request_headers().items()
        assert name == LOG_CONTEXT_HEADER
        assert read_header([value]) == {
            "job_id": "ajob_1",
            "attempt_id": _LARGEST,
            "thread_id": "athr_1",
            "sandbox_id": "asbx_1",
        }
    with bind(thread_id="athr_2"):
        assert request_headers() == {LOG_CONTEXT_HEADER: "thread_id=athr_2"}


def test_the_longest_ids_fit_in_the_header() -> None:
    longest = "a" * 128
    with bind(job_id=longest, attempt_id=_LARGEST, thread_id=longest, sandbox_id=longest):
        [value] = request_headers().values()
    assert len(read_header([value])) == 4


def test_a_header_with_anything_wrong_in_it_gives_no_id() -> None:
    headers = [
        [],
        [""],
        ["job_id=ajob_1", "job_id=ajob_1"],
        ["job_id=ajob_1;job_id=ajob_1"],
        ["job_id=ajob_1;"],
        ["job_id=ajob_1; attempt_id=3"],
        ["job_id=ajob_1;user_id=user_1"],
        ["job_id=ajob_1;attempt_id"],
        ["job_id=ajob_1;thread_id="],
        ["job_id=ajob_1;thread_id=a b"],
        ["job_id=ajob_1;thread_id=" + "a" * 129],
        *(
            [f"job_id=ajob_1;attempt_id={wrong}"]
            for wrong in ("0", "-3", "+3", "03", "3.0", "1_0", "\u0663", "three", str(_LARGEST + 1))
        ),
        ["job_id=ajob_1;thread_id=" + "a" * 500],
    ]
    assert not [values for values in headers if read_header(values) != {}]


def test_asyncios_own_lines_get_no_ids() -> None:
    """It reports a lost task whenever the garbage collector finds it."""
    bind_process(thread_id="athr_process")
    with _logger("asyncio") as (logger, ids), bind(job_id="ajob_1"):
        logger.info("Task was destroyed but it is pending!")
    assert ids() == [{}]
