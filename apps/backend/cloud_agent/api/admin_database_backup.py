"""Download a full backup of the Agent database from Admin → Database, off until turned on.

``pg_dump``'s output is streamed, so nothing is written to the control plane's disk. The
password travels in ``PGPASSWORD``, never on the command line, and the process gets ``PATH`` and
its own ``PG*`` settings alone. Saved secrets in the dump stay encrypted under the settings root
key.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from urllib.parse import unquote, unquote_plus, urlsplit, urlunsplit

import anyio
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel
from starlette.responses import StreamingResponse

from cloud_agent import settings
from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    log_admin_action,
    verify_admin_access,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent.storage.assembly import Storage

logger = logging.getLogger(__name__)

SETTING = "database_backup_download"
PG_DUMP = "pg_dump"
_DATABASE_URL = "AGENT_DATABASE_URL"
_CHUNK_BYTES = 64 * 1024
#: The end of pg_dump's error output kept for the log; it never reaches a response.
_STDERR_BYTES = 4096
_SCHEMES = {"postgresql", "postgres", "postgresql+asyncpg", "postgres+asyncpg"}

TURNED_OFF = (
    "Database backup download is turned off. Turn on Backup download "
    "in Admin → Settings → Security."
)

_running = False


router = admin_router("/admin/agent", tags=["admin-database"])


class DatabaseBackupStatus(BaseModel):
    """Whether a backup may be downloaded, and whether this image can make one."""

    enabled: bool
    available: bool


def pg_dump_path() -> str | None:
    """The ``pg_dump`` this process would run, or ``None`` when it is not installed."""
    return shutil.which(PG_DUMP)


def dump_connection(dsn: str) -> tuple[str, str | None]:
    """Split *dsn* into a libpq URI without its password, and the password.

    The password is the user part's or else the query's, as asyncpg takes it. libpq has no
    environment variable for ``sslpassword``, so a URL that holds one is refused.

    A ValueError names no part of it.
    """
    parts = urlsplit(dsn)
    if parts.scheme not in _SCHEMES or not parts.netloc:
        raise ValueError("AGENT_DATABASE_URL is not a postgresql:// URL.")
    userinfo, at, hostport = parts.netloc.rpartition("@")
    user, colon, password = userinfo.partition(":")
    netloc = f"{user}@{hostport}" if at and user else hostport
    given = unquote(password) if colon else None
    kept = []
    for pair in parts.query.split("&"):
        key, _, value = pair.partition("=")
        name = unquote(key)
        if name == "sslpassword":
            raise ValueError(
                "AGENT_DATABASE_URL contains sslpassword, which pg_dump would show on its "
                "command line. Use a client key without a passphrase to download backups."
            )
        if name != "password":
            kept.append(pair)
        elif not password:
            given = unquote_plus(value)
    uri = urlunsplit(("postgresql", netloc, parts.path, "&".join(kept), ""))
    return uri, given


def _environment(password: str | None) -> dict[str, str]:
    environment = {
        "PATH": os.environ.get("PATH", os.defpath),
        "PGCONNECT_TIMEOUT": "10",
        "PGAPPNAME": "cloud-agent-backup",
    }
    if password is not None:
        environment["PGPASSWORD"] = password
    return environment


def _filename(uri: str) -> str:
    database = urlsplit(uri).path.lstrip("/") or "database"
    safe = "".join(c if c.isascii() and (c.isalnum() or c in "-_") else "_" for c in database)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"cloud-agent-{safe[:64]}-{stamp}.dump"


async def _tail(stream: asyncio.StreamReader) -> bytes:
    """Read *stream* to its end, keeping only the last few kilobytes."""
    kept = b""
    while chunk := await stream.read(_CHUNK_BYTES):
        kept = (kept + chunk)[-_STDERR_BYTES:]
    return kept


async def _stop(process: asyncio.subprocess.Process, stderr: asyncio.Task[bytes]) -> bytes:
    """End *process* if it still runs, and return the end of what it wrote to stderr."""
    if process.returncode is None:
        process.kill()
    await process.wait()
    try:
        return await stderr
    except (OSError, ValueError):
        return b""


@router.get("/database-backup", response_model=DatabaseBackupStatus)
async def database_backup_status() -> DatabaseBackupStatus:
    """Say whether the setting allows a download and ``pg_dump`` is installed."""
    return DatabaseBackupStatus(
        enabled=settings.boolean_setting(SETTING), available=pg_dump_path() is not None
    )


def _prepare() -> tuple[str, str, str | None]:
    """Check what a backup needs before anything starts: ``pg_dump``, URI, password."""
    if not settings.boolean_setting(SETTING):
        # 409, not 403: the page reads a 403 as lost admin access.
        raise HTTPException(status_code=409, detail=TURNED_OFF)
    executable = pg_dump_path()
    if executable is None:
        raise HTTPException(
            status_code=503, detail="pg_dump is not installed in this control-plane image."
        )
    try:
        uri, password = dump_connection(os.environ.get(_DATABASE_URL, ""))
    except ValueError as refused:
        raise HTTPException(status_code=503, detail=str(refused)) from None
    if _running:
        raise HTTPException(
            status_code=409,
            detail="A database backup is already being prepared. Try again when it finishes.",
        )
    return executable, uri, password


@router.post("/database-backup")
async def download_database_backup(
    request: Request,
    admin: str = Depends(verify_admin_access),
    store: Storage | None = Depends(get_storage),
) -> StreamingResponse:
    """Stream a ``pg_dump --format=custom`` of the Agent database as a download."""
    global _running
    executable, uri, password = _prepare()
    client_ip = get_client_ip(request)

    async def audit(success: bool, size: int) -> None:
        await log_admin_action(
            store,
            client_ip,
            "agent.database.backup.download",
            details={"bytes": size},
            actor_id=admin,
            success=success,
        )

    _running = True
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            "--format=custom",
            "--no-password",
            f"--dbname={uri}",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_environment(password),
        )
    except OSError:
        _running = False
        logger.warning("Could not start pg_dump for a database backup", exc_info=True)
        await audit(False, 0)
        raise HTTPException(status_code=503, detail="pg_dump could not be started.") from None
    stdout = process.stdout
    assert stdout is not None and process.stderr is not None
    stderr = asyncio.create_task(_tail(process.stderr))
    try:
        first = await stdout.read(_CHUNK_BYTES)
    except BaseException:
        with anyio.CancelScope(shield=True):
            await _stop(process, stderr)
        _running = False
        raise
    if not first:
        # pg_dump wrote nothing: it could not connect or read the schema.
        message = await _stop(process, stderr)
        _running = False
        logger.warning(
            "pg_dump exited with status %s before writing a backup: %s",
            process.returncode,
            message.decode("utf-8", "replace").strip(),
        )
        await audit(False, 0)
        raise HTTPException(
            status_code=503,
            detail="pg_dump could not back up the database. The control-plane log has its error.",
        )

    async def body() -> AsyncIterator[bytes]:
        global _running
        size, finished = len(first), False
        try:
            yield first
            while chunk := await stdout.read(_CHUNK_BYTES):
                size += len(chunk)
                yield chunk
            finished = await process.wait() == 0
            if not finished:
                # Ending the stream with an error aborts the response, so the
                # browser reports a failed download instead of saving a cut one.
                raise RuntimeError(f"pg_dump exited with status {process.returncode}")
        finally:
            # A client that goes away cancels this generator; finish regardless.
            with anyio.CancelScope(shield=True):
                message = await _stop(process, stderr)
                _running = False
                if not finished:
                    logger.warning(
                        "Database backup ended after %d bytes; pg_dump said: %s",
                        size,
                        message.decode("utf-8", "replace").strip(),
                    )
                await audit(finished, size)

    filename = _filename(uri)
    return StreamingResponse(
        body(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
