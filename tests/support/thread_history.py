"""Conversations with many turns written in bulk, for the history paging tests.

:func:`history` stores a conversation of ``turns`` turns, its rows inserted
directly rather than one turn at a time.
"""

from __future__ import annotations

from tests.support.agent_jobs import create_job as _create_job


async def history(store, db, turns, content="reply"):
    root = await _create_job(store)
    async with db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_jobs(id,thread_id,user_id,parent_job_id,turn_no,native_turn_no,task_prompt,runtime,model,state) "
            "SELECT 'history_'||n,$1,$2,$3,n,n,'prompt '||n,'codex','model','succeeded' FROM generate_series(2,$4::int)n",
            root["thread_id"],
            root["user_id"],
            root["id"],
            turns,
        )
        # Interleave IDs across turns; replies are inserted before their prompts.
        await conn.execute(
            "INSERT INTO agent_thread_messages(thread_id,job_id,role,content,mid_turn) "
            "SELECT thread_id,id,'assistant',$2,FALSE FROM agent_jobs WHERE thread_id=$1 ORDER BY turn_no DESC",
            root["thread_id"],
            content,
        )
        await conn.execute(
            "INSERT INTO agent_thread_messages(thread_id,job_id,role,content,mid_turn) "
            "SELECT thread_id,id,'user','steering '||turn_no,TRUE FROM agent_jobs WHERE thread_id=$1 ORDER BY turn_no",
            root["thread_id"],
        )
        await conn.execute(
            "INSERT INTO agent_thread_messages(thread_id,job_id,role,content,mid_turn) "
            "SELECT thread_id,id,'user',task_prompt,FALSE FROM agent_jobs WHERE thread_id=$1 AND turn_no>1 ORDER BY turn_no DESC",
            root["thread_id"],
        )
    return root
