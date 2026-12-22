"""The Context dashboard's per-request categories and session token summary.

Layout and charts adapt bowenliang123/dsh-context (Apache-2.0, commit
32982aa6aa2c70fbda6b81281de98a72ea625001). Recorded content is an estimate of stored text by
category: a request's vector is what the conversation recorded before it. A completed compaction
starts the carried content over, and a retried attempt's content is not carried into the next turn.
CLI system prompts and tool schemas are never stored; the member's request meter sizes them
(``context_profile.main_prefix``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.context.context_profile import main_prefix, profile_is_current
from cloud_agent.context.context_running import CONTENT_TO_POINT, POINT_CATEGORIES

_INDEX = {key: index for index, key in enumerate(POINT_CATEGORIES)}
#: Categories every request carries that only the request meter can size.
NOT_RECORDED: tuple[str, ...] = ("system_prompt", "tool_schemas")


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _profile(attempt: Mapping[str, Any]) -> Mapping[str, Any] | None:
    profile = attempt.get("profile")
    return profile if isinstance(profile, Mapping) and profile_is_current(profile) else None


def platform_key(event: Any) -> Literal["inject", "skill"] | None:
    """The category a profile event of the platform's prompt wrapping counts in, or None."""
    if not isinstance(event, Mapping) or event.get("kind") != "injection":
        return None
    source = str(event.get("source") or "")
    if not source.startswith("platform_"):
        return None
    return "skill" if source == "platform_skills" else "inject"


def platform_tokens(event: Mapping[str, Any]) -> int:
    """One platform wrapping's estimated size."""
    return _int(event.get("tokens"))


def platform_vector(profile: Mapping[str, Any] | None) -> list[int]:
    """What the platform wrapped this attempt's prompt in: skills apart, the rest injected."""
    vector = [0] * len(POINT_CATEGORIES)
    for event in (profile or {}).get("events") or []:
        key = platform_key(event)
        if key is not None:
            vector[_INDEX[key]] += platform_tokens(event)
    return vector


def _add(left: Sequence[int], right: Sequence[int]) -> list[int]:
    return [a + b for a, b in zip(left, right, strict=True)]


class CategoryCarry:
    """Walks a conversation's turns, giving each request its recorded categories."""

    def __init__(self) -> None:
        self.carried = [0] * len(POINT_CATEGORIES)
        self._job_base = list(self.carried)

    def start_job(self, job: Mapping[str, Any]) -> None:
        """A turn begins: its own prompt joins what is carried.

        A Fork's copy of its source's turn adds nothing: its content is stored with the source.
        """
        prompt = [0] * len(POINT_CATEGORIES)
        if not job.get("copied"):
            prompt[_INDEX["user"]] = _int(job.get("prompt_tokens"))
        self._job_base = _add(self.carried, prompt)

    def attempt_base(self, profile: Mapping[str, Any] | None) -> list[int]:
        """One attempt starts from the turn's base and its own platform wrapping."""
        return _add(self._job_base, platform_vector(profile))

    @staticmethod
    def point(base: Sequence[int], raw: Mapping[str, Any]) -> list[int] | None:
        """A request's vector; None when the profile kept none for it."""
        local = raw.get("categories")
        if not isinstance(local, list) or len(local) != len(POINT_CATEGORIES):
            return None
        local = [_int(value) for value in local]
        return local if raw.get("compacted_in_attempt") else _add(base, local)

    def end_job(self, kept: Mapping[str, Any] | None) -> None:
        """The turn's kept (latest) attempt decides what the next turn starts from."""
        profile = _profile(kept) if kept is not None else None
        base = self.attempt_base(profile)
        tail = (profile or {}).get("content_tail")
        if not isinstance(tail, Mapping):
            self.carried = base
            return
        values = tail.get("categories") or {}
        local = [_int(values.get(key)) for key in POINT_CATEGORIES]
        self.carried = local if tail.get("compacted") else _add(base, local)


class SessionCategoryShare(BaseModel):
    """One category of recorded content, estimated."""

    model_config = ConfigDict(extra="forbid")

    key: str
    tokens: int = Field(ge=0)
    items: int = Field(ge=0)


class SessionTokens(BaseModel):
    """The conversation's recorded content, each stored item once, in its turns' kept attempts."""

    model_config = ConfigDict(extra="forbid")

    #: Ahead of the stored content, the system prompt and tool schemas (items: its tools) the latest
    #: measured turn's agent sent.
    recorded: list[SessionCategoryShare]
    recorded_total: int = Field(ge=0)
    #: Every request carries these, but nothing measured them.
    not_recorded: list[str] = Field(default_factory=lambda: list(NOT_RECORDED))
    #: Turns whose kept attempt has a current profile, and turns in all.
    turns_read: int = Field(ge=0)
    turns: int = Field(ge=0)
    truncated: bool = False


def session_tokens(
    jobs: Sequence[Mapping[str, Any]],
    by_job: Mapping[str, Sequence[Mapping[str, Any]]],
) -> SessionTokens:
    """Recorded content of the kept attempts; a Fork's copied turns belong to its source."""
    jobs = [job for job in jobs if not job.get("copied")]
    tokens = dict.fromkeys(POINT_CATEGORIES, 0)
    items = dict.fromkeys(POINT_CATEGORIES, 0)
    turns_read = 0
    truncated = False
    prefix: Mapping[str, Any] | None = None
    for job in jobs:
        prompt = _int(job.get("prompt_tokens"))
        tokens["user"] += prompt
        items["user"] += 1 if prompt else 0
        attempts = by_job.get(str(job["job_id"])) or []
        kept = _profile(attempts[-1]) if attempts else None
        if kept is None:
            continue
        turns_read += 1
        prefix = main_prefix(kept) or prefix
        for index, value in enumerate(platform_vector(kept)):
            tokens[POINT_CATEGORIES[index]] += value
            items[POINT_CATEGORIES[index]] += 1 if value else 0
        content = kept.get("content") or {}
        truncated = truncated or bool(content.get("truncated"))
        for name, share in (content.get("categories") or {}).items():
            category = CONTENT_TO_POINT.get(name)
            if category is not None and isinstance(share, Mapping):
                tokens[category] += _int(share.get("tokens"))
                items[category] += _int(share.get("items"))
    measured = _prefix_shares(prefix)
    return SessionTokens(
        recorded=[
            *(share for share in measured if share.tokens),
            *(
                SessionCategoryShare(key=key, tokens=tokens[key], items=items[key])
                for key in POINT_CATEGORIES
                if tokens[key]
            ),
        ],
        recorded_total=sum(tokens.values()) + sum(share.tokens for share in measured),
        not_recorded=[key for key in NOT_RECORDED if key not in {s.key for s in measured}],
        turns_read=turns_read,
        turns=len(jobs),
        truncated=truncated,
    )


def _prefix_shares(prefix: Mapping[str, Any] | None) -> list[SessionCategoryShare]:
    """The system prompt and tool schemas one measured prefix carried."""
    if prefix is None:
        return []
    return [
        SessionCategoryShare(
            key="system_prompt",
            tokens=_int(prefix.get("system_tokens")),
            items=_int(prefix.get("system_parts")),
        ),
        SessionCategoryShare(
            key="tool_schemas",
            tokens=_int(prefix.get("tool_tokens")),
            items=_int(prefix.get("tool_count")),
        ),
    ]


def step_durations(points: Sequence[Any], spans: Mapping[int, int]) -> dict[int, int]:
    """Event-derived step time per request index, within its own attempt only.

    A step runs from a request's usage event to the next one's in the same attempt, or to the
    attempt's last event (``spans``, ms): never across attempts, so a retry's wait is nobody's step.
    """
    durations: dict[int, int] = {}
    for current, following in zip(points, [*points[1:], None], strict=False):
        start = _epoch_ms(current.at)
        if start is None:
            continue
        if following is not None and following.attempt_id == current.attempt_id:
            end = _epoch_ms(following.at)
        else:
            end = spans.get(current.attempt_id)
        if end is not None and end >= start:
            durations[current.index] = end - start
    return durations


def _epoch_ms(value: Any) -> int | None:
    if isinstance(value, datetime):
        return int(value.timestamp() * 1000)
    if isinstance(value, str):
        try:
            return int(datetime.fromisoformat(value).timestamp() * 1000)
        except ValueError:
            return None
    return None
