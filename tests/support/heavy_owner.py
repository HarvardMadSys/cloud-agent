"""One owner's long history among many short ones, for the tests of how an owner's reads are planned.

``seed_one_heavy_owner`` writes, on the connection it is given, ``HEAVY_OWNER``'s
conversations (``HEAVY_CHATS_PER_REPO`` in each of four repos, five turns each)
among ``LIGHT_OWNERS`` other owners' one two-turn conversation each, a read
receipt for each conversation's newest turn, and analyzes the three tables. The
average owner is then small and this one large, so a plan made for the average
owner reads all of this one's rows where one made for them reads only the rows
asked for.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import asyncpg

#: The owner with the long history.
HEAVY_OWNER = "user-1"

#: The owner whose lists are read holds this many conversations in each of four
#: repos, five turns each, and has read every one of them.
HEAVY_CHATS_PER_REPO = 50

#: Owners sharing the tables with them, one two-turn conversation each, so that
#: the average owner is small, as on a deployment with many owners.
LIGHT_OWNERS = 300


async def seed_one_heavy_owner(conn: asyncpg.Connection) -> None:
    """``HEAVY_OWNER``'s long history among many short ones, read, and analyzed."""
    await conn.execute(
        """
        INSERT INTO agent_threads
            (id, user_id, repo, title, title_source, setup_script, execution_profile)
        SELECT 'athr_heavy_' || g, $1, 'org/repo-' || g % 4, 'history', 'fallback',
               NULL, 'trusted-v1'
        FROM generate_series(1, $2) g
        UNION ALL
        SELECT 'athr_light_' || g, 'light-' || g, 'org/light', 'history', 'fallback',
               NULL, 'trusted-v1'
        FROM generate_series(1, $3) g
        """,
        HEAVY_OWNER,
        4 * HEAVY_CHATS_PER_REPO,
        LIGHT_OWNERS,
    )
    await conn.execute(
        """
        INSERT INTO agent_jobs
            (id, thread_id, user_id, parent_job_id, turn_no, native_turn_no,
             task_prompt, runtime, model, state)
        SELECT 'ajob' || substr(t.id, 5) || '_' || turn, t.id, t.user_id,
               CASE WHEN turn > 1 THEN 'ajob' || substr(t.id, 5) || '_' || (turn - 1) END,
               turn, turn, 'p', 'claude-code', 'glm-5.1', 'succeeded'
        FROM agent_threads t
        CROSS JOIN LATERAL generate_series(1, CASE WHEN t.user_id = $1 THEN 5 ELSE 2 END) turn
        """,
        HEAVY_OWNER,
    )
    await conn.execute(
        """
        INSERT INTO agent_conversation_read_receipts (user_id, thread_id, job_id, turn_no)
        SELECT DISTINCT ON (thread_id) user_id, thread_id, id, turn_no
        FROM agent_jobs
        ORDER BY thread_id, turn_no DESC
        """
    )
    await conn.execute("ANALYZE agent_threads, agent_jobs, agent_conversation_read_receipts")
