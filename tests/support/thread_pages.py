"""A conversation's history as one page, in the shape the real page read returns."""

from __future__ import annotations

from typing import Any


def whole_page(
    thread: dict[str, Any], jobs: list[dict[str, Any]], messages: list[dict[str, Any]]
) -> dict[str, Any]:
    """Every turn and message on one page, newest first, as ``read_thread_page`` shapes it.

    ``jobs`` are the conversation's turns in order; ``thread`` carries its own
    fields (id, repo, title, archived and timestamps).
    """
    turn_no = {job["id"]: job["turn_no"] for job in jobs}
    entries = [
        {"job_id": job["id"], "turn_no": job["turn_no"], "phase": -1, "id": 0} for job in jobs
    ]
    entries += [
        {
            "job_id": message["job_id"],
            "turn_no": turn_no[message["job_id"]],
            # A turn's opening prompt sorts before the rest of it.
            "phase": 0 if message["role"] == "user" and not message.get("mid_turn") else 1,
            "id": message["id"],
        }
        for message in messages
    ]
    entries.sort(key=lambda entry: (entry["turn_no"], entry["phase"], entry["id"]), reverse=True)
    return {
        **thread,
        "current_job_id": jobs[-1]["id"],
        "current_turn_no": jobs[-1]["turn_no"],
        "jobs": jobs,
        "messages": messages,
        "_entries": entries,
        "_has_more": False,
    }
