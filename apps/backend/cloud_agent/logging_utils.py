"""Module loggers for the control plane.

The entrypoint installs a handler from the environment and :func:`apply_logging_settings` changes it
when an administrator saves new settings. Call sites pass structured fields in ``extra``.
"""

from __future__ import annotations

import logging
from typing import Any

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
    "apply_logging_settings",
    "configure_process_logging",
    "get_logger",
]

_process_handler: logging.StreamHandler[Any] | None = None


def get_logger(name: str | None = None) -> logging.Logger:
    """Return a module logger; handler configuration belongs to the entrypoint."""
    return logging.getLogger(name or __name__)


def _host_only_urls(record: logging.LogRecord) -> bool:
    """Cut each URL an HTTPX record names to its scheme and host: the rest can be a credential."""
    if isinstance(record.args, tuple):
        record.args = tuple(
            f"{arg.scheme}://{arg.netloc.decode()}" if isinstance(arg, httpx.URL) else arg
            for arg in record.args
        )
    return True


def configure_process_logging(level: str | None = None, log_format: str | None = None) -> None:
    """Configure logging for the entrypoint, and keep the handler for the saved settings."""
    global _process_handler
    installed = logging_utils.configure_process_logging(_host_only_urls, level, log_format)
    _process_handler = installed or _process_handler


def apply_logging_settings(level: str, log_format: str) -> bool:
    """Update the handler this service installed; False when an embedding process owns logging.

    The level is the root logger's alone. uvicorn's loggers have their own, so its access log keeps
    every request, and its errors, at any level.
    """
    root = logging.getLogger()
    handler = _process_handler
    if handler is None or root.handlers != [handler]:
        return False
    handler.setFormatter(JsonLogFormatter() if log_format == "json" else TextLogFormatter())
    root.setLevel(level)
    return True
