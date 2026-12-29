"""Random attempts with what each of their requests carried, counted beside them.

A :class:`Story` writes the records of an attempt and, as plain :class:`Text` values, what its agent
read and wrote. :func:`requests_of` counts from those alone what each request of a conversation
carried, so it knows nothing of spans or their sizes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from itertools import takewhile
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from cloud_agent_shared.text_tokens import size_of
from cloud_agent_shared.trajectory.records import End, Grow, Note, Open

if TYPE_CHECKING:
    import random
    from collections.abc import Sequence

    from cloud_agent_shared.trajectory.records import Ending, Record

_WORDS: Final = ("run", "the tests", "naïve café", "先看测试", "🚀", '"quoted"\n', "x" * 60, "é")


class Text(NamedTuple):
    """A text of the main agent's context."""

    no: int
    side: str
    category: str
    text: str
    #: What was added to the text's size: the name of the tool that was called.
    name: str = ""
    platform: bool = False

    @property
    def tokens(self) -> int:
        """Its estimated tokens."""
        return size_of(self.name + self.text).tokens


class Asked(NamedTuple):
    """A request that counts, by its answer."""

    no: int
    size: int | None


class Compacted(NamedTuple):
    """The context was emptied."""

    no: int


type Beat = Text | Asked | Compacted


@dataclass
class Story:
    """One attempt. ``told`` has what happened to the main agent's context, in order."""

    chance: random.Random
    records: list[Record] = field(default_factory=list)
    told: list[Beat] = field(default_factory=list)
    subagent_requests: int = 0
    _last_no: int = 0
    #: Calls that returned while their work went on.
    _background: list[int] = field(default_factory=list)

    def go_on(self, steps: int) -> Story:
        """Let ``steps`` more things happen."""
        happens = [self._answer] * 5 + [
            self._message,
            self._event,
            self._compaction,
            self._background_work,
        ]
        for _ in range(steps):
            self.chance.choice(happens)()
        return self

    def words(self) -> str:
        """A text, never empty."""
        return " ".join(self.chance.choices(_WORDS, k=self.chance.choice([1, 2, 5, 12])))

    def _open(self, kind: Any, **known: Any) -> int:
        self._last_no += 1
        self.records.append(Open(no=self._last_no, kind=kind, **known))
        return self._last_no

    def _message(self) -> None:
        text = self.words()
        self.told.append(
            Text(self._open("message", state="done", input=text), "input", "user", text)
        )

    def _event(self) -> None:
        name, category = self.chance.choice(
            [
                ("context_injection", "inject"),
                ("compaction_summary", "summary"),
                ("tool_result", "tool_results"),
                ("platform_memory", "inject"),
                ("platform_skills", "skill"),
                ("runtime_log", None),
                ("context_injection", None),
            ]
        )
        text, state = self.words(), "done"
        if name == "context_injection" and category is None:
            state = "failed"
        platform = name.startswith("platform_")
        # Of the platform's texts only the size is known.
        size = size_of(text)
        said = (
            {"facts": {"output_chars": size.chars, "output_estimate": size.tokens}}
            if platform
            else {"output": text}
        )
        no = self._open("event", name=name, state=state, **said)
        if category is not None:
            self.told.append(Text(no, "output", category, text, platform=platform))

    def _compaction(self) -> None:
        if self.chance.random() < 0.6:
            return
        if self.chance.random() < 0.5:
            self._compacted(self._open("event", name="compact_boundary", state="done"), None)
            return
        no = self._open("event", name="compaction_start")
        if self.chance.random() < 0.3:
            self._message()
        state: Ending = self.chance.choice(["done", "done", "failed", "stopped"])
        summary = self.words() if self.chance.random() < 0.5 else None
        self.records.append(End(no=no, state=state, output=summary))
        if state == "done":
            self._compacted(no, summary)

    def _compacted(self, no: int, summary: str | None) -> None:
        self.told.append(Compacted(no))
        if summary is not None:
            self.told.append(Text(no, "output", "summary", summary))

    def _answer(self, agent: int | None = None) -> None:
        """A request with its answer, and then the results of its calls."""
        of_agent = {"agent": agent, "parent": agent or 0}
        no = self._open("answer", **of_agent)
        size = self.chance.choice([None, self.chance.randrange(1, 90_000)])
        end = self.chance.choice(["done", "done", "failed", "stopped", None])
        if size is not None or end == "done":
            if agent is None:
                self.told.append(Asked(no, size))
            else:
                self.subagent_requests += 1
        for _ in range(self.chance.randrange(3)):
            self._write(no, agent)
        calls = [self._call(no, agent) for _ in range(self.chance.randrange(3))]
        facts = {} if size is None else {"prompt_tokens": size}
        if end is not None:
            self.records.append(End(no=no, state=end, facts=facts))
        elif facts:
            self.records.append(Note(no=no, facts=facts))
        self.chance.shuffle(calls)
        for call in calls:
            self._return(call, agent)

    def _write(self, answer: int, agent: int | None) -> None:
        kind, category = self.chance.choice([("text", "assistant"), ("thinking", "reasoning")])
        written = {"agent": agent, "parent": answer}
        text = self.words()
        if self.chance.random() < 0.4:
            no = self._open(kind, state="done", output=text, **written)
        else:
            no = self._open(kind, **written)
            text = self._grow(no, text)
            if self.chance.random() < 0.1:
                return  # It never ended, so nobody knows that the model wrote it.
            state: Ending = self.chance.choice(["done", "done", "failed"])
            whole = self.chance.choice([None, text])
            self.records.append(End(no=no, state=state, output=whole))
        if agent is None:
            self.told.append(Text(no, "output", category, text))

    def _grow(self, no: int, text: str) -> str:
        """Tell ``text`` in pieces, of which a retry can cut the first ones."""
        if self.chance.random() < 0.3:
            self.records += [Grow(no=no, text=self.words()), Grow(no=no, text=self.words())]
            self.records.append(Grow(no=no, text="", reset=True))
        middle = self.chance.randrange(len(text) + 1)
        self.records += [Grow(no=no, text=text[:middle]), Grow(no=no, text=text[middle:])]
        return text

    def _call(self, answer: int, agent: int | None) -> int:
        name = self.chance.choice(["Bash", "Read", "Skill"])
        given = self.chance.choice([self.words(), {"command": self.words(), "n": 3}, None])
        no = self._open("tool", name=name, input=given, agent=agent, parent=answer)
        if given is not None and agent is None:
            text = given if isinstance(given, str) else json.dumps(given, ensure_ascii=False)
            self.told.append(Text(no, "input", "tool_calls", text, name))
        return no

    def _return(self, call: int, agent: int | None) -> None:
        text = self.words()
        if self.chance.random() < 0.2:
            self.records += [Grow(no=call, text=text), Note(no=call, facts={"returned_ms": 5})]
            self._background.append(call)
        elif self.chance.random() < 0.3:
            self.records.append(End(no=call, output=self._grow(call, text) and None))
        else:
            state: Ending = self.chance.choice(["done", "failed"])
            self.records.append(End(no=call, state=state, output=text))
        if agent is None:
            self.told.append(Text(call, "output", "tool_results", text))

    def _background_work(self) -> None:
        """A subagent answers, or work that went on after its call returned is over."""
        if not self._background:
            return
        if self.chance.random() < 0.5:
            self._answer(self.chance.choice(self._background))
            return
        over = self._background.pop(self.chance.randrange(len(self._background)))
        self.records.append(End(no=over))


@dataclass(frozen=True)
class Turn:
    """A turn's prompt, and its attempts by their ids."""

    prompt: Text | None
    attempts: Sequence[tuple[int, Story]]


class Held(NamedTuple):
    """A text of the context, with the attempt it is of. A prompt has none."""

    attempt_id: int | None
    text: Text


class Carried(NamedTuple):
    """One request of a conversation and what it carried."""

    attempt_id: int
    asked: Asked
    held: list[Held]
    #: The recorded texts of the turns up to then, without those of replaced attempts.
    recorded: int
    after_compaction: bool


def requests_of(turns: Sequence[Turn]) -> list[Carried]:
    """Every request of a conversation of ``turns``, with what it carried, one text after another."""
    found: list[Carried] = []
    context: list[Held] = []
    recorded = compactions = seen = 0
    for turn in turns:
        if turn.prompt is not None:
            context = [*context, Held(None, turn.prompt)]
            recorded += 1
        begun = (context, recorded)
        for attempt_id, story in turn.attempts:
            context, recorded = list(begun[0]), begun[1]
            for beat in story.told:
                if isinstance(beat, Compacted):
                    context = []
                    compactions += 1
                elif isinstance(beat, Text):
                    context.append(Held(attempt_id, beat))
                    recorded += not beat.platform
                else:
                    found.append(
                        Carried(attempt_id, beat, list(context), recorded, compactions > seen)
                    )
                    seen = compactions
    return found


def left_by(story: Story) -> list[Text]:
    """What the story's texts leave to a later request: all since the last compaction."""
    since = list(takewhile(lambda beat: not isinstance(beat, Compacted), reversed(story.told)))
    return [beat for beat in reversed(since) if isinstance(beat, Text)]
