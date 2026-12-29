"""What a call between two programs says.

A :class:`Call` is data. The sender builds its request from one and the receiver its route, so the
two cannot differ in a path, a type or a status. Each side keeps its own HTTP code.
"""

from __future__ import annotations

from dataclasses import KW_ONLY, dataclass
from typing import Any, Final, Literal
from urllib.parse import quote

from pydantic import BaseModel

#: On an answer that declines a call: the code of the :class:`Refusal` it is.
REFUSAL_HEADER: Final = "X-Refusal"


class NoFields(BaseModel):
    """The request of a call whose path says everything."""


class Done(BaseModel):
    """The answer of a call that has nothing to tell."""

    ok: bool


@dataclass(frozen=True, slots=True)
class Refusal:
    """One way a receiver declines a call: a code for the caller, and the status it comes with.

    The code is in :data:`REFUSAL_HEADER`, and a sentence for a person in the answer's ``detail``.
    Neither repeats a value of the request, which can be a credential or a prompt.
    """

    code: str
    status: int


NOT_FOUND: Final = Refusal("not_found", 404)
CONFLICT: Final = Refusal("conflict", 409)
#: The receiver takes the request's type and not its value.
INVALID: Final = Refusal("invalid", 422)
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
    #: 422 to a request that breaks its type, 500 when it fails and 503 while it stops, and none of
    #: those has a code.
    refusals: tuple[Refusal, ...] = ()
    #: How long the caller waits for the answer, unless it has less time.
    timeout_s: float
    #: Whether the same request may be sent again when nobody knows what became of the first one.
    #: ``False`` also where no caller needs that.
    repeatable: bool

    def url_path(self, **values: str) -> str:
        """The path with each value quoted into its place.

        Raises:
            ValueError: A value is ``.`` or ``..``, which an HTTP client takes for a step in the
                path and would send as another address.
        """
        for name, value in values.items():
            if value in {".", ".."}:
                raise ValueError(f"{name} in {self.path} cannot be a step in a path")
        return self.path.format(**{name: quote(value, safe="") for name, value in values.items()})

    def query(self, request: Request) -> dict[str, Any] | None:
        """The query that carries the ``request`` of a GET: its fields that are not ``None``."""
        if self.method != "GET":
            return None
        return request.model_dump(mode="json", exclude_none=True, warnings=False) or None

    def body(self, request: Request) -> dict[str, Any] | None:
        """The JSON object that carries ``request``, or ``None`` for a GET, which has no body."""
        if self.method == "GET":
            return None
        # A warning would quote a value of another type than its field's.
        return request.model_dump(mode="json", warnings=False)

    def refusal(self, status: int, code: str | None) -> Refusal | None:
        """The refusal of this call that an answer names; ``None`` for any other failure."""
        return next(
            (known for known in self.refusals if (known.status, known.code) == (status, code)), None
        )
