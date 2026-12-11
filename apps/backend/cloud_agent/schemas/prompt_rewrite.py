"""What a draft rewrite is asked and what it answers."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from cloud_agent_shared.model_connections import CONNECTION_ID_PATTERN

#: The longest draft a rewrite reads, and the longest prompt it answers.
MAX_PROMPT_CHARS = 32000
MAX_QUESTIONS = 4


class _RewriteModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class PromptRewriteAnswer(_RewriteModel):
    """One clarification question and the owner's answer to it."""

    question: str = Field(min_length=1, max_length=1000)
    answer: str = Field(max_length=5000)


class PromptRewriteRequest(_RewriteModel):
    """A draft, the model to rewrite it with, and the answers to its questions.

    It names no job, repository or conversation: a rewrite reads the draft
    alone.
    """

    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    model: str = Field(min_length=1, max_length=200)
    model_connection_id: str = Field(
        pattern=CONNECTION_ID_PATTERN,
        description=(
            "The connection `model` is called on: one of the owner's own, or one the "
            "deployment provides."
        ),
    )
    clarify: bool = Field(
        default=False,
        description="Answer clarification questions first, unless `answers` are sent.",
    )
    answers: list[PromptRewriteAnswer] = Field(default_factory=list, max_length=MAX_QUESTIONS)


class PromptRewriteQuestions(_RewriteModel):
    """Questions to answer before asking for the rewrite."""

    kind: Literal["questions"] = "questions"
    questions: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(
        min_length=2, max_length=MAX_QUESTIONS
    )

    @field_validator("questions")
    @classmethod
    def unique_questions(cls, value: list[str]) -> list[str]:
        """Refuse a question asked twice."""
        if len({question.casefold() for question in value}) != len(value):
            raise ValueError("Clarification questions must be distinct")
        return value


class PromptRewritePrompt(_RewriteModel):
    """The rewritten prompt, for its owner to review before sending."""

    kind: Literal["prompt"] = "prompt"
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)


PromptRewriteResponse = Annotated[
    PromptRewriteQuestions | PromptRewritePrompt, Field(discriminator="kind")
]
REWRITE_RESPONSE: TypeAdapter[PromptRewriteQuestions | PromptRewritePrompt] = TypeAdapter(
    PromptRewriteResponse
)

__all__ = [
    "MAX_PROMPT_CHARS",
    "REWRITE_RESPONSE",
    "PromptRewriteAnswer",
    "PromptRewritePrompt",
    "PromptRewriteQuestions",
    "PromptRewriteRequest",
    "PromptRewriteResponse",
]
