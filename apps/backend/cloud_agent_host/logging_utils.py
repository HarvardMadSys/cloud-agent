"""Module loggers for the host package, and the entrypoints' one logging setup."""

from __future__ import annotations

import logging
import os

import httpx

from cloud_agent_shared.logging_utils import (
    JsonLogFormatter,
    TextLogFormatter,
    adopt_uvicorn_loggers,
)

#: The host process log level.
ENV_LOG_LEVEL = "AGENT_LOG_LEVEL"

#: ``json`` renders one JSON object per record; anything else keeps the text format.
ENV_LOG_FORMAT = "AGENT_LOG_FORMAT"


class _UrlWithoutQuery(logging.Filter):
    """Drop the query from each URL an HTTPX record names: a presigned URL's signature."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                arg.copy_with(query=None) if isinstance(arg, httpx.URL) and arg.query else arg
                for arg in record.args
            )
        return True


def get_logger(name: str) -> logging.Logger:
    """Return a module logger; handler configuration belongs to the entrypoint."""
    return logging.getLogger(name)


def configure_process_logging(level: str | None = None, log_format: str | None = None) -> None:
    """Configure root logging for a host process entrypoint.

    A root logger that already has handlers keeps its own setup. ``level`` and ``log_format``
    default to the environment's; an unknown format falls back to text and says so.
    """
    httpx_logger = logging.getLogger("httpx")
    if not any(isinstance(existing, _UrlWithoutQuery) for existing in httpx_logger.filters):
        httpx_logger.addFilter(_UrlWithoutQuery())
    resolved = (level or os.environ.get(ENV_LOG_LEVEL) or "INFO").upper()
    requested = (log_format or os.environ.get(ENV_LOG_FORMAT) or "text").strip().lower()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter() if requested == "json" else TextLogFormatter())
    logging.basicConfig(level=resolved, handlers=[handler])
    if requested == "json":
        if handler in logging.getLogger().handlers:
            # Only when this call configured logging: an embedding process keeps its own.
            adopt_uvicorn_loggers()
        return
    if requested != "text":
        get_logger(__name__).warning(
            "unrecognised %s=%r; logging as text", ENV_LOG_FORMAT, requested
        )
