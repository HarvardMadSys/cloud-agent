"""Module loggers for the host package.

The gateway's ``serving.utils.logging`` couples ``get_logger`` to its JSON
formatter and per-request context machinery — none of which exists on a host.
The moved modules only ever call ``get_logger(__name__)``, so this shim keeps
exactly that surface. Copied-not-imported per the migration rule that the
gateway is reached over HTTP only.

The source's ``get_logger`` also *initialised* logging as a side effect (root
handler, level from env); this shim does not, and
``tests/unit/test_logging_utils.py`` pins that no-side-effects contract.
Configuration happens exactly once instead, when a process entrypoint calls
:func:`configure_process_logging` — the runner's ``main()`` does. An embedding
process that configured logging first keeps its own setup: ``basicConfig`` is
a no-op once the root logger has handlers.

:class:`JsonLogFormatter` comes from :mod:`cloud_agent_shared.logging_utils`,
and the control plane renders with the same class. The runner image ships
that package but not the web service, so the shared package is the one place
both can import it from, and :class:`TextLogFormatter` with it. Host modules
pass structured fields — ``extra={"event": ..., "job_id": ...}``: the text
format appends them to the line as ``key=value``, and a host that sets
``AGENT_LOG_FORMAT=json`` gets one object per record instead.

HTTPX logs each request's method and URL at INFO, the level a host logs at.
The query of a presigned archive URL is its signature, which sends that
request for whoever reads it until it expires, so a configured host process
logs URLs without their query.
"""

from __future__ import annotations

import logging
import os

import httpx

from cloud_agent_shared.logging_utils import (
    JsonLogFormatter,
    TextLogFormatter,
    adopt_uvicorn_loggers,
)

#: Set the host process log level without touching code or flags.
ENV_LOG_LEVEL = "AGENT_LOG_LEVEL"

#: ``json`` renders one JSON object per record; anything else keeps the text
#: format. Set by the operator on the machine, like the level beside it.
ENV_LOG_FORMAT = "AGENT_LOG_FORMAT"


#: The logger HTTPX names each request on.
_HTTPX_LOGGER = "httpx"


class _UrlWithoutQuery(logging.Filter):
    """Have each URL an HTTPX record names appear without its query.

    The line keeps the method, host, path and status; only the query goes,
    where a presigned URL carries its signature.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                arg.copy_with(query=None) if isinstance(arg, httpx.URL) and arg.query else arg
                for arg in record.args
            )
        return True


def _log_urls_without_query() -> None:
    """Install :class:`_UrlWithoutQuery` on HTTPX's logger, once."""
    httpx_logger = logging.getLogger(_HTTPX_LOGGER)
    if not any(isinstance(existing, _UrlWithoutQuery) for existing in httpx_logger.filters):
        httpx_logger.addFilter(_UrlWithoutQuery())


def get_logger(name: str | None = None) -> logging.Logger:
    """Return a module logger; handler configuration belongs to the entrypoint."""
    return logging.getLogger(name or __name__)


def configure_process_logging(level: str | None = None, log_format: str | None = None) -> None:
    """Configure root logging for a host process entrypoint.

    The one sanctioned place logging gets set up — module import must stay
    side-effect free. Defers to any configuration already in place: if the
    root logger has handlers (an embedding app, or pytest's capture), its
    handlers and level stay as they are, which is what makes calling it from
    ``main()`` safe everywhere. Either way, HTTPX's request log names URLs
    without their query from then on: a signed URL in a log is a credential.

    Args:
        level: Level name to use; defaults to ``AGENT_LOG_LEVEL`` or INFO.
        log_format: ``json`` or ``text``; defaults to ``AGENT_LOG_FORMAT`` or
            text. An unrecognised value falls back to text and says so, because
            a misspelled log format is not worth refusing to start over.
    """
    _log_urls_without_query()
    resolved = (level or os.environ.get(ENV_LOG_LEVEL) or "INFO").upper()
    requested = (log_format or os.environ.get(ENV_LOG_FORMAT) or "text").strip().lower()
    if requested == "json":
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        logging.basicConfig(level=resolved, handlers=[handler])
        if handler in logging.getLogger().handlers:
            # Only when this call is the one that configured logging. An
            # embedding process that got there first keeps its own setup, and
            # reshaping uvicorn's loggers around a handler we did not install
            # is not ours to do.
            adopt_uvicorn_loggers()
        return
    handler = logging.StreamHandler()
    handler.setFormatter(TextLogFormatter())
    logging.basicConfig(level=resolved, handlers=[handler])
    if requested != "text":
        get_logger(__name__).warning(
            "unrecognised %s=%r; logging as text", ENV_LOG_FORMAT, requested
        )
