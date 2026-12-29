"""What a call between two programs says.

A :class:`Call` is data. The sender builds its request from one and the receiver its route, so the
two cannot differ in a path, a type or a status. Each side keeps its own HTTP code.
"""

from __future__ import annotations

from dataclasses import KW_ONLY, dataclass
from typing import Any, Final, Literal
from urllib.parse import quote

from pydantic import BaseModel


class NoFields(BaseModel):
    """The request of a call whose path says everything: an empty object."""


@dataclass(frozen=True, slots=True)
class Refusal:
    """One way a receiver declines a call: a code for the caller, and the status that carries it.

    A sentence for a person may go with it. Neither repeats a value of the request, which can be a
    credential or a prompt.
    """

    code: str
    status: int


NOT_FOUND: Final = Refusal("not_found", 404)
CONFLICT: Final = Refusal("conflict", 409)
UNAVAILABLE: Final = Refusal("unavailable", 503)


@dataclass(frozen=True, slots=True)
class Call[Request: BaseModel, Answer: BaseModel]:
    """One call: how it is addressed, what goes each way, and how its caller may use it.

    The receiver validates the request and the caller the answer. Neither checks what it sends, so
    each builds its own with ``model_construct``. An answer's type ignores a field it does not know.
    """

    method: Literal["GET", "POST", "PUT", "DELETE"]
    #: With a ``{name}`` for each value the path carries.
    path: str
    _: KW_ONLY
    request: type[Request]
    answer: type[Answer]
    #: The refusals of its own. Any receiver also answers 401 to a caller without its credential,
    #: 422 to a request that breaks its type, 500 when it fails and 503 while it stops.
    refusals: tuple[Refusal, ...] = ()
    #: How long the caller waits for the answer.
    timeout_s: float
    #: The most of an answer the caller reads, or ``None`` where it reads it whole.
    largest_answer_bytes: int | None = None
    #: Whether the same request may be sent again when nobody knows what became of the first one.
    repeatable: bool
    #: Whether the call can start a stopped container, which its caller then has to count first.
    may_start_container: bool = False

    def url_path(self, **values: str) -> str:
        """The path with each value quoted into its place."""
        return self.path.format(**{name: quote(value, safe="") for name, value in values.items()})

    def body(self, request: Request) -> dict[str, Any]:
        """The JSON object that carries ``request``."""
        return request.model_dump(mode="json")

    def refusal(self, status: int) -> Refusal | None:
        """The refusal of this call that ``status`` carries; ``None`` for any other failure."""
        return next((refusal for refusal in self.refusals if refusal.status == status), None)
