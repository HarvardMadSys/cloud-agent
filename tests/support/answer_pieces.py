"""Random logs of turns whose answers were streamed in pieces, as the harnesses store them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import random

_TEXTS = ["Hello ", "", " ", "\n", "\ufeff", "你好", "**bold** ", "x"]

Event = tuple[str, dict[str, Any]]


def random_attempt(rnd: random.Random) -> list[Event]:
    """One attempt: answers that may overlap, be rewritten, be named again or never complete."""
    events: list[Event] = []
    waiting: list[Event] = []
    for n in range(rnd.randrange(1, 6)):
        name = f"a{rnd.randrange(n + 1)}" if rnd.random() < 0.15 else f"a{n}"
        for _ in range(rnd.randrange(8)):
            piece = {
                "protocol": "reply-preview",
                "preview_id": name,
                "delta": rnd.choice(_TEXTS),
                **({"reset": True} if rnd.random() < 0.1 else {}),
            }
            events.append(("raw", piece))
            if rnd.random() < 0.15:
                events.append(_other(rnd, len(events)))
        fate = rnd.random()
        if fate < 0.75:
            message = (
                "message",
                {
                    "text": f"answer {n}",
                    "preview_id": name,
                    **({"id": f"m{n}"} if rnd.random() < 0.5 else {}),
                    **({"parent_tool_use_id": "call"} if rnd.random() < 0.05 else {}),
                },
            )
            # OpenCode's messages come together at the end of the turn, the others' at once.
            (waiting if fate < 0.25 else events).append(message)
            if rnd.random() < 0.05:
                events.append(("raw", {**piece_of(name), "delta": "late"}))
        for _ in range(rnd.randrange(3)):
            events.append(_other(rnd, len(events)))
    return events + waiting


def piece_of(name: str) -> dict[str, Any]:
    return {"protocol": "reply-preview", "preview_id": name}


def _other(rnd: random.Random, n: int) -> Event:
    return rnd.choice(
        [
            ("tool_use", {"id": f"t{n}", "name": "Bash", "input": {"command": "ls"}}),
            ("tool_result", {"tool_use_id": f"t{n - 1}", "content": "out"}),
            ("thinking", {"text": f"thought {n}"}),
            ("usage", {"usage_id": f"m{rnd.randrange(4)}", "output_tokens": n}),
            ("message", {"text": f"plain {n}"}),
            ("raw", {"method": "thread/status/changed", "params": {}}),
            ("error", {"detail": "It failed"}),
            ("lifecycle", {"phase": "compact_boundary"}),
        ]
    )
