"""Module loggers for the control plane.

The entrypoint installs a handler from the environment and :func:`apply_logging_settings` changes it
when an administrator saves new settings. Call sites pass structured fields in ``extra``.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from cloud_agent_shared.logging_utils import (
    JsonLogFormatter,
    TextLogFormatter,
    adopt_uvicorn_loggers,
)

ENV_LOG_LEVEL = "AGENT_LOG_LEVEL"

#: ``json`` renders one JSON object per record; anything else keeps the text format.
ENV_LOG_FORMAT = "AGENT_LOG_FORMAT"

_process_handler: logging.StreamHandler[Any] | None = None
_process_owns_uvicorn = False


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
    """Configure root logging for the entrypoint, deferring to any configuration in place."""
    global _process_handler, _process_owns_uvicorn
    logging.getLogger("httpx").addFilter(_host_only_urls)
    resolved = (level or os.environ.get(ENV_LOG_LEVEL) or "INFO").upper()
    requested = (log_format or os.environ.get(ENV_LOG_FORMAT) or "text").strip().lower()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter() if requested == "json" else TextLogFormatter())
    logging.basicConfig(level=resolved, handlers=[handler])
    if handler in logging.getLogger().handlers:
        _process_handler = handler
        _process_owns_uvicorn = requested == "json"
        if requested == "json":
            # Only the handler this process installed may adopt uvicorn.
            adopt_uvicorn_loggers()
    if requested not in {"text", "json"}:
        get_logger(__name__).warning(
            "unrecognised %s=%r; logging as text", ENV_LOG_FORMAT, requested
        )


def apply_logging_settings(level: str, log_format: str) -> bool:
    """Update the handler this service installed; False when an embedding process owns logging."""
    global _process_owns_uvicorn
    root = logging.getLogger()
    handler = _process_handler
    if handler is None or root.handlers != [handler]:
        return False
    handler.setFormatter(JsonLogFormatter() if log_format == "json" else TextLogFormatter())
    handler.setLevel(level)
    root.setLevel(level)
    if log_format == "json" and not _process_owns_uvicorn:
        adopt_uvicorn_loggers()
        _process_owns_uvicorn = True
    return True
