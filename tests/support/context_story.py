"""Random attempts, with what their agents read and wrote counted beside their records.

A :class:`Story` writes the records of one attempt and keeps, as plain :class:`Text` values, what
entered its agent's context. :func:`requests_of` adds up from those alone what each request of a
conversation carried. It knows nothing of spans, of places in a log or of stored sizes.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from cloud_agent_shared.text_tokens import TextSize, size_of
from cloud_agent_shared.trajectory.records import End, Grow, Note, Open

if TYPE_CHECKING:
    import random
    from collections.abc import Sequence

    from cloud_agent_shared.trajectory.records import Ending, Record

_WORDS: Final = ("run", "the tests", "naïve café", "先看测试", "🚀", '"quoted"\n', "x" * 60, "é")
#: The events with a text, and what that is in the agent's context.
_EVENTS: Final = {
    "context_injection": "inject",
    "compaction_summary": "summary",
    "tool_result": "tool_results",
    "platform_memory": "inject",
    "platform_skills": "skill",
    "runtime_log": None,
}


class Text(NamedTuple):
    """A text that entered the agent's context."""

    #: The number and the side of the span it is of. A prompt has the id of its turn.
    key: str
    category: str
    text: str
    #: The tool or the event.
    name: str | None = None
    cut: bool = False
    platform: bool = False

    @property
    def size(self) -> TextSize:
        """Its size. Of a call, the model wrote the name too."""
        called = self.name or "" if self.category == "tool_calls" else ""
        return size_of(called + self.text)


class Asked(NamedTuple):
    """A request, by the answer to it."""

    no: int
    at: datetime
    size: int | None


class Compacted(NamedTuple):
    """The agent's context was emptied."""


class _Call(NamedTuple):
    no: int
    name: str
    agent: int | None


class Story:
    """One attempt that does random things."""

    def __init__(self, chance: random.Random, began: datetime, *, steps: int) -> None:
        """Let ``steps`` things happen from ``began`` on."""
        self.records: list[Record] = []
        #: What happened to the main agent's context, in order.
        self.told: list[Text | Asked | Compacted] = []
        self.subagent_requests = 0
        #: When the last thing that it recorded began or ended.
        self.last = began
        self._chance = chance
        self._now = began
        self._no = 0
        #: The calls that the model waits for, and those whose work goes on without it.
        self._waiting: list[_Call] = []
        self._working: list[_Call] = []
        self._skills: list[int] = []
        happens = [self._ask] * 6 + [self._delegate] * 2 + [self._hear, self._inject, self._compact]
        for _ in range(steps):
            chance.choice(happens)()
            self._return()

    @property
    def texts(self) -> list[Text]:
        """Every text that entered the agent's context."""
        return [told for told in self.told if isinstance(told, Text)]

    # ── what happens ──────────────────────────────────────────────────────

    def _ask(self, agent: int | None = None) -> None:
        """A request and its answer, which has texts and calls."""
        chance = self._chance
        answer = self._open("answer", agent=agent, parent=agent or 0)
        size = chance.choice([None, chance.randrange(1, 90_000)])
        end = chance.choice(["done", "done", "failed", "stopped", None])
        # One that broke off before its size was told does not count.
        if size is not None or end == "done":
            if agent is None:
                self.told.append(Asked(answer, self._now, size))
            else:
                self.subagent_requests += 1
        for _ in range(chance.randrange(3)):
            self._write(agent, answer)
        for _ in range(chance.randrange(3)):
            self._call(agent, answer)
        facts = {} if size is None else {"prompt_tokens": size}
        if end is not None:
            self._end(answer, state=end, facts=facts)
        elif facts:
            self.records.append(Note(no=answer, facts=facts))

    def _write(self, agent: int | None, answer: int) -> None:
        kind, category = self._chance.choice([("text", "assistant"), ("thinking", "reasoning")])
        text = self._words()
        if self._chance.random() < 0.1:
            # It never ended, so nobody knows that the model wrote it.
            self._grow(self._open(kind, agent=agent, parent=answer), text)
            return
        state = self._chance.choice(["done", "done", "failed"])
        no, cut = self._say(kind, text, state, agent=agent, parent=answer)
        self._enters(agent, Text(f"{no}:output", category, text, cut=cut))

    def _call(self, agent: int | None, answer: int) -> None:
        """A tool call, which the model waits for, or which returns at once."""
        chance = self._chance
        name = chance.choice(["Bash", "Read", "Skill"])
        # The database writes an object's shortest names first, and so does this.
        given = chance.choice([self._words(), {"n": 3, "command": self._words()}, None])
        cut = given is not None and chance.random() < 0.1
        result = self._words()
        way = chance.choice(["waits", "waits", "waits", "goes on", "told once over"])
        over = {"state": "done", "output": result} if way == "told once over" else {}
        no = self._open(
            "tool",
            name=name,
            input=given,
            agent=agent,
            parent=answer,
            facts={"input_truncated": True} if cut else {},
            **over,
        )
        if given is not None:
            text = given if isinstance(given, str) else json.dumps(given, ensure_ascii=False)
            self._enters(agent, Text(f"{no}:input", "tool_calls", text, name, cut))
        if way == "waits":
            self._waiting.append(_Call(no, name, agent))
        else:
            self._enters(agent, Text(f"{no}:output", "tool_results", result, name))
        if way == "goes on":
            self._grow(no, result)
            self.records.append(Note(no=no, facts={"returned_ms": 5}))
            self._working.append(_Call(no, name, agent))
        if name == "Skill" and agent is None:
            self._skills.append(no)

    def _return(self) -> None:
        """Most calls return, in any order. Some do only during a later request."""
        for call in self._chance.sample(self._waiting, len(self._waiting)):
            if self._chance.random() < 0.8:
                self._waiting.remove(call)
                text = self._words()
                cut = self._finish(call.no, text, self._chance.choice(["done", "failed"]))
                told = Text(f"{call.no}:output", "tool_results", text, call.name, cut)
                self._enters(call.agent, told)
        for call in list(self._working):
            if self._chance.random() < 0.2:
                self._working.remove(call)
                self._end(call.no)

    def _delegate(self) -> None:
        """A subagent asks its model, or has its own context compacted."""
        calls = self._waiting + self._working
        if not calls:
            return
        agent = self._chance.choice(calls).no
        if self._chance.random() < 0.8:
            self._ask(agent)
        else:
            self._open("event", name="compact_boundary", state="done", agent=agent, parent=agent)

    def _hear(self) -> None:
        text = self._words()
        no = self._open("message", state="done", input=text)
        self._enters(None, Text(f"{no}:input", "user", text))

    def _inject(self) -> None:
        name, category = self._chance.choice(list(_EVENTS.items()))
        text, state = self._words(), self._chance.choice(["done", "done", "failed"])
        if name.startswith("platform_"):
            # Only its size is known.
            chars, tokens = size_of(text)
            size = {"output_chars": chars, "output_estimate": tokens}
            no = self._open("event", name=name, state="done", facts=size)
            self._enters(None, Text(f"{no}:output", str(category), text, name, platform=True))
            return
        cause = self._chance.choice([0, *self._skills]) if name == "context_injection" else 0
        no, cut = self._say("event", text, state, name=name, parent=cause)
        if state == "done" and category is not None:
            category = "skill" if cause else category
            self._enters(None, Text(f"{no}:output", category, text, name, cut))

    def _compact(self) -> None:
        if self._chance.random() < 0.5:
            self._open("event", name="compact_boundary", state="done")
            self.told.append(Compacted())
            return
        name = "compaction_start"
        no = self._open("event", name=name)
        if self._chance.random() < 0.3:
            self._hear()
        state, cut = self._chance.choice(["done", "done", "failed", "stopped"]), False
        summary = self._chance.choice([None, self._words()])
        if summary is None:
            self._end(no, state=state)
        else:
            cut = self._finish(no, summary, state)
        if state == "done":
            self.told.append(Compacted())
            if summary is not None:
                self._enters(None, Text(f"{no}:output", "summary", summary, name, cut))

    # ── how it is told ────────────────────────────────────────────────────

    def _enters(self, agent: int | None, text: Text) -> None:
        """Keep a text of the main agent's context. A subagent has its own."""
        if agent is None:
            self.told.append(text)

    def _say(self, kind: Any, text: str, state: Ending, **known: Any) -> tuple[int, bool]:
        """A span whose output is ``text``, told at once or as it came, and whether it was cut."""
        if self._chance.random() < 0.6:
            no = self._open(kind, **known)
            return no, self._finish(no, text, state)
        cut = self._chance.random() < 0.1
        facts = {"output_truncated": True} if cut else {}
        return self._open(kind, state=state, output=text, facts=facts, **known), cut

    def _finish(self, no: int, text: str, state: Ending) -> bool:
        """End a span whose output is ``text``, told whole or in pieces, and whether it was cut."""
        cut = self._chance.random() < 0.1
        over: dict[str, Any] = {"state": state, "facts": {"output_truncated": True} if cut else {}}
        # What a failed try wrote first, which ``text`` takes the place of.
        tried = self._chance.random() < 0.3
        if tried:
            self._grow(no, self._words())
        if self._chance.random() < 0.5:
            self._end(no, output=text, **over)
        else:
            middle = self._chance.randrange(len(text) + 1)
            self._grow(no, text[:middle], reset=tried)
            self._grow(no, text[middle:])
            self._end(no, **over)
        return cut

    def _open(self, kind: Any, **known: Any) -> int:
        self._no += 1
        self.records.append(Open(no=self._no, kind=kind, at=self._tick(), **known))
        self.last = self._now
        return self._no

    def _grow(self, no: int, text: str, *, reset: bool = False) -> None:
        self.records.append(Grow(no=no, text=text, at=self._tick(), reset=reset))

    def _end(self, no: int, **known: Any) -> None:
        self.records.append(End(no=no, at=self._tick(), **known))
        self.last = self._now

    def _tick(self) -> datetime:
        self._now += timedelta(milliseconds=self._chance.randrange(3_000))
        return self._now

    def _words(self) -> str:
        """A text, never empty."""
        return " ".join(self._chance.choices(_WORDS, k=self._chance.choice([1, 2, 5, 12])))


class Turn(NamedTuple):
    """A turn of a conversation, with its attempts by their ids."""

    job_id: str
    #: None for a fork's copy of a turn, whose texts are with the conversation it came from.
    prompt: str | None
    attempts: Sequence[tuple[int, Story]]


class Request(NamedTuple):
    """One request of a conversation, and the texts that it carried, in order."""

    span_id: str
    size: int | None
    step_ms: int
    after_compaction: bool
    texts: list[Text]
    #: How many texts it did not carry since they had been compacted, or since a later attempt took
    #: the place of theirs. Those of the platform are not among them.
    compacted: int
    replaced: int


def requests_of(turns: Sequence[Turn]) -> list[Request]:
    """Every request of a conversation of ``turns``."""
    found: list[Request] = []
    context: list[Text] = []
    compacted = replaced = 0
    after_compaction = False
    for turn in turns:
        if turn.prompt is not None:
            context = [*context, Text(turn.job_id, "user", turn.prompt)]
        begun = (context, compacted)
        for place, (attempt_id, story) in enumerate(turn.attempts):
            if place:
                replaced += _own(turn.attempts[place - 1][1].texts)
            context, compacted = begun
            asked = [told for told in story.told if isinstance(told, Asked)]
            nexts = iter([*(each.at for each in asked[1:]), story.last])
            for told in story.told:
                if isinstance(told, Compacted):
                    compacted += _own(context)
                    context, after_compaction = [], True
                elif isinstance(told, Text):
                    context = [*context, told._replace(key=f"{attempt_id}:{told.key}")]
                else:
                    step = (next(nexts) - told.at) // timedelta(milliseconds=1)
                    found.append(
                        Request(
                            span_id=f"{attempt_id}:{told.no}",
                            size=told.size,
                            step_ms=step,
                            after_compaction=after_compaction,
                            texts=context,
                            compacted=compacted,
                            replaced=replaced,
                        )
                    )
                    after_compaction = False
    return found


def _own(texts: Sequence[Text]) -> int:
    return sum(not text.platform for text in texts)
