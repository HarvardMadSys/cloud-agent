"""One DSN, two drivers: the service reads it with asyncpg, Alembic through SQLAlchemy.

SQLAlchemy's synchronous engine resolves a bare ``postgresql://`` to psycopg2, which this
project does not ship, and cannot use an async driver at all.
"""

from __future__ import annotations

#: The sync driver this project depends on.
SYNC_DRIVER = "postgresql+psycopg"

_REWRITTEN = ("postgresql+asyncpg://", "postgres+asyncpg://", "postgresql://", "postgres://")


def sync_sqlalchemy_url(dsn: str) -> str:
    """Return ``dsn`` addressed through psycopg 3, unless it names another sync driver.

    For Alembic only: the service itself needs an asyncpg DSN.
    """
    for prefix in _REWRITTEN:
        if dsn.startswith(prefix):
            return f"{SYNC_DRIVER}://{dsn[len(prefix) :]}"
    return dsn
