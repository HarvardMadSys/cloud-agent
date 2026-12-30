"""The text log format keeps a record's ``extra`` fields, as ``key=value``.

Call sites keep the message a bare event name and pass what an operator needs
in ``extra``. The text format, the default in both packages, used to render
``%(message)s`` alone. A staging control plane logged
``agent_host_sandbox_manager_unreachable`` and
``compute_operation_needs_attention`` more than 2,000 times in ten hours, and
not one line said which host, which operation, or why.
"""

from __future__ import annotations

import contextlib
import io
import logging

import pytest

from cloud_agent import logging_utils as control_plane
from cloud_agent_host import logging_utils as host
from cloud_agent_shared import logging_utils as shared


@contextlib.contextmanager
def _text_logger(name: str):
    """A logger wired to a text handler over a buffer, detached from root."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(shared.TextLogFormatter())
    logger = logging.getLogger(f"test_log_text_formatter.{name}")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    try:
        yield logger, stream
    finally:
        logger.handlers = []


def _line(stream: io.StringIO) -> str:
    """The record's first line, without the timestamp the format starts with."""
    first = stream.getvalue().splitlines()[0]
    return first.split(" - ", 1)[1]


def test_fields_follow_the_message_in_the_order_given() -> None:
    with _text_logger("fields") as (logger, stream):
        logger.warning(
            "agent_host_sandbox_manager_unreachable",
            extra={
                "event": "agent_host_sandbox_manager_unreachable",
                "host": "compute-12b5",
                "sandbox_manager_error": "credential not configured",
            },
        )
    assert _line(stream) == (
        "test_log_text_formatter.fields - WARNING - agent_host_sandbox_manager_unreachable"
        ' host=compute-12b5 sandbox_manager_error="credential not configured"'
    )


def test_an_event_that_only_repeats_the_message_is_left_out() -> None:
    with _text_logger("event") as (logger, stream):
        logger.info("started", extra={"event": "started"})
        logger.info("a summary line", extra={"event": "agent_summary"})
    lines = [line.split(" - ", 1)[1] for line in stream.getvalue().splitlines()]
    assert lines == [
        "test_log_text_formatter.event - INFO - started",
        "test_log_text_formatter.event - INFO - a summary line event=agent_summary",
    ]


def test_a_field_the_message_already_names_is_not_repeated() -> None:
    """A few call sites write their fields into the message in their own rendering."""
    with _text_logger("named") as (logger, stream):
        logger.warning(
            "sandbox discard refused: %s",
            "barriers=stop_archive_pending status=409",
            extra={
                "event": "sandbox_discard_refused",
                "barriers": ["stop_archive_pending"],
                "status": 409,
                "detail": "left out of the summary",
            },
        )
    assert _line(stream) == (
        "test_log_text_formatter.named - WARNING - sandbox discard refused: "
        "barriers=stop_archive_pending status=409 "
        'event=sandbox_discard_refused detail="left out of the summary"'
    )


@pytest.mark.parametrize(
    ("message", "left_out"),
    [
        ("job_id=ajob_1", True),
        ("claimed (job_id=ajob_1, host=a)", True),
        ("'GET /v1/jobs?job_id=ajob_2 HTTP/1.1' 200", False),
        ("job_id=ajob_12", False),
        ("job_id=ajob_1-b", False),
        ("source_job_id=ajob_1", False),
        ("job_id=", False),
    ],
)
def test_an_id_is_left_out_only_if_the_message_has_that_id(message: str, left_out: bool) -> None:
    """A name with another value hid it, and the caller of a request writes its query string."""
    with _text_logger("ids") as (logger, stream):
        logger.info(message, extra={"job_id": "ajob_1", "attempt_id": 3})
    fields = "attempt_id=3" if left_out else "job_id=ajob_1 attempt_id=3"
    assert _line(stream) == f"test_log_text_formatter.ids - INFO - {message} {fields}"


def test_fields_follow_a_message_that_ends_with_a_newline() -> None:
    """uvicorn's message about an unhandled error does."""
    with _text_logger("newline") as (logger, stream):
        logger.error("Exception in ASGI application\n", extra={"job_id": "ajob_1"})
    assert _line(stream).endswith(" - ERROR - Exception in ASGI application job_id=ajob_1")


def test_a_record_without_fields_reads_as_it_always_did() -> None:
    with _text_logger("plain") as (logger, stream):
        logger.info("hello %s", "world")
    assert _line(stream) == "test_log_text_formatter.plain - INFO - hello world"


def test_each_value_splits_unambiguously() -> None:
    cases = [
        ("job-7", "job-7"),
        ("", '""'),
        ("two words", '"two words"'),
        ("a=b", '"a=b"'),
        ('say "hi"', '"say \\"hi\\""'),
        ("中文", "中文"),
        (41, "41"),
        (True, "true"),
        (None, "null"),
        (["a", "b"], '["a","b"]'),
        ({"n": 1}, '{"n":1}'),
    ]
    with _text_logger("values") as (logger, stream):
        for value, _ in cases:
            logger.info("probe", extra={"field": value})
    rendered = [line.partition(" probe field=")[2] for line in stream.getvalue().splitlines()]
    assert rendered == [expected for _, expected in cases]


def test_a_value_that_json_cannot_encode_is_printed_not_raised() -> None:
    class Opaque:
        def __str__(self) -> str:
            return "opaque!"

    with _text_logger("opaque") as (logger, stream):
        logger.info("probe", extra={"detail": Opaque()})
    assert _line(stream).endswith(' probe detail="opaque!"')


def test_fields_stay_on_the_first_line_before_a_traceback() -> None:
    with _text_logger("exc") as (logger, stream):
        try:
            raise ValueError("boom")
        except ValueError:
            logger.exception("agent_probe_failed", extra={"job_id": "job-7"})
    lines = stream.getvalue().splitlines()
    assert lines[0].endswith("agent_probe_failed job_id=job-7")
    assert lines[1] == "Traceback (most recent call last):"
    assert lines[-1] == "ValueError: boom"


class _Unreachable(RuntimeError):
    """A failure that names, for the log, all its traceback would say."""

    log_reason = "host-a:8092 ConnectError: refused"


def test_a_failure_with_its_own_reason_is_one_line() -> None:
    with _text_logger("reason") as (logger, stream):
        try:
            raise _Unreachable("Try again.") from OSError("refused")
        except _Unreachable:
            logger.exception("agent_probe_failed", extra={"job_id": "job-7"})
    assert _line(stream).endswith(
        'agent_probe_failed job_id=job-7 exc="host-a:8092 ConnectError: refused"'
    )
    assert len(stream.getvalue().splitlines()) == 1


def test_an_error_while_handling_such_a_failure_keeps_its_traceback() -> None:
    with _text_logger("chained") as (logger, stream):
        try:
            try:
                raise _Unreachable("Try again.")
            except _Unreachable as exc:
                raise KeyError("a bug in the handler") from exc
        except KeyError:
            logger.exception("agent_probe_failed")
    written = stream.getvalue()
    assert "_Unreachable: Try again." in written
    assert written.splitlines()[-1] == "KeyError: 'a bug in the handler'"


def test_uvicorns_coloured_copy_of_its_message_is_not_a_field() -> None:
    with _text_logger("uvicorn") as (logger, stream):
        logger.info("Started", extra={"color_message": "\x1b[32mStarted\x1b[0m"})
    assert _line(stream) == "test_log_text_formatter.uvicorn - INFO - Started"


@contextlib.contextmanager
def _pristine_root():
    """Run with a factory-fresh root logger, restoring the real one after."""
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    root.handlers.clear()
    root.setLevel(logging.WARNING)
    try:
        yield root
    finally:
        root.handlers.clear()
        root.handlers.extend(saved_handlers)
        root.setLevel(saved_level)


@pytest.mark.parametrize("module", [control_plane, host], ids=["control_plane", "host"])
def test_both_packages_log_text_with_its_fields(module, monkeypatch) -> None:
    monkeypatch.delenv(module.ENV_LOG_FORMAT, raising=False)
    with _pristine_root() as root:
        module.configure_process_logging()
        assert isinstance(root.handlers[0].formatter, shared.TextLogFormatter)
    assert module.TextLogFormatter is shared.TextLogFormatter


def test_the_control_planes_saved_setting_switches_back_to_text_with_fields(monkeypatch) -> None:
    monkeypatch.delenv(control_plane.ENV_LOG_FORMAT, raising=False)
    with _pristine_root() as root:
        control_plane.configure_process_logging(log_format="json")
        assert isinstance(root.handlers[0].formatter, shared.JsonLogFormatter)
        assert control_plane.apply_logging_settings("INFO", "text")
        assert isinstance(root.handlers[0].formatter, shared.TextLogFormatter)
