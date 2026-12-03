"""A conversation title written straight into Postgres, for the admin observability tests.

:func:`safe_title` gives a job's conversation a generated title.
"""

from __future__ import annotations


async def safe_title(db, store, job, title="Example task"):
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET title = $2, title_source = 'generated' WHERE id = $1",
            job["thread_id"],
            title,
        )
