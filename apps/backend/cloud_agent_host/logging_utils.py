"""Module loggers for the host package, and its entrypoints' logging setup."""

from __future__ import annotations

import logging

import httpx

from cloud_agent_shared import logging_utils
from cloud_agent_shared.logging_utils import (
    ENV_LOG_FORMAT,
    ENV_LOG_LEVEL,
    JsonLogFormatter,
    TextLogFormatter,
)

__all__ = [
    "ENV_LOG_FORMAT",
    "ENV_LOG_LEVEL",
    "JsonLogFormatter",
    "TextLogFormatter",
    "configure_process_logging",
    "get_logger",
]


def _urls_without_query(record: logging.LogRecord) -> bool:
    """Drop the query from each URL an HTTPX record names: a presigned URL's signature."""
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
    """Configure logging for a host process entrypoint."""
    logging_utils.configure_process_logging(_urls_without_query, level, log_format)
