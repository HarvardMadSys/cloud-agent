"""Pins the logging shim's contract — including the gap the entrypoint closes."""

from __future__ import annotations

import logging

import httpx

from cloud_agent_host.logging_utils import configure_process_logging, get_logger


def test_configures_nothing_as_a_side_effect() -> None:
    """The shim must not touch global logging state."""
    root_handlers_before = list(logging.getLogger().handlers)
    root_level_before = logging.getLogger().level

    get_logger("cloud_agent_host.probe")

    assert list(logging.getLogger().handlers) == root_handlers_before
    assert logging.getLogger().level == root_level_before


def _pristine_root():
    """Context: run with a factory-fresh root logger, restoring it after."""
    import contextlib

    @contextlib.contextmanager
    def ctx():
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

    return ctx()


def test_configure_process_logging_makes_info_reach_a_handler(monkeypatch) -> None:
    """The deferred register's required positive test (the runner-logging row)."""
    monkeypatch.delenv("AGENT_LOG_LEVEL", raising=False)
    with _pristine_root() as root:
        configure_process_logging()

        assert root.handlers, "entrypoint configuration produced no handler"
        records: list[logging.LogRecord] = []
        capture = logging.Handler()
        capture.emit = records.append  # type: ignore[method-assign]
        root.addHandler(capture)

        get_logger("cloud_agent_host.sandbox").info(
            "agent_sandbox_spawn", extra={"event": "agent_sandbox_spawn"}
        )

        assert any(r.getMessage() == "agent_sandbox_spawn" for r in records)


def test_configure_process_logging_has_httpx_log_urls_without_their_query(monkeypatch) -> None:
    """A presigned URL's query is its signature, and HTTPX logs URLs at INFO."""
    httpx_logger = logging.getLogger("httpx")
    monkeypatch.setattr(httpx_logger, "filters", [])
    with _pristine_root() as root:
        root.addHandler(logging.NullHandler())

        configure_process_logging()
        configure_process_logging()

    assert len(httpx_logger.filters) == 1
    url = httpx.URL("https://bucket.s3.example/key.tar?X-Amz-Signature=abc123")
    record = httpx_logger.makeRecord(
        "httpx", logging.INFO, __file__, 0, "HTTP Request: %s %s", ("PUT", url), None
    )
    assert httpx_logger.filter(record)
    assert record.getMessage() == "HTTP Request: PUT https://bucket.s3.example/key.tar"


def test_configure_process_logging_honours_the_env_level(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_LOG_LEVEL", "debug")
    with _pristine_root() as root:
        configure_process_logging()
        assert root.level == logging.DEBUG
