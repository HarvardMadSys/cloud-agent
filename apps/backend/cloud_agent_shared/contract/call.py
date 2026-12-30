"""What a call between two programs says.

A :class:`Call` is data. The sender builds its request from one and the receiver its route, so the
two cannot differ in a path, a type or a status. Each side keeps its own HTTP code.
"""

from __future__ import annotations

from dataclasses import KW_ONLY, dataclass
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, Self
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Strict, ValidationError, WrapValidator

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: On an answer that declines a call: the code of the :class:`Refusal` it is.
REFUSAL_HEADER: Final = "X-Refusal"


class NoFields(BaseModel):
    """The request of a call whose path says everything."""


class Done(BaseModel):
    """The answer of a call that has nothing to tell."""

    ok: bool


class Unread(BaseModel):
    """What a caller reads of an answer that it uses nothing of: that it is a JSON object."""


def readable_or[Default](default: Callable[[], Default]) -> WrapValidator:
    """Has a field hold ``default`` where its value breaks its type.

    For one that nobody acts on, or whose reader takes ``default`` for no proof. It must not decide
    what becomes of the rest of the answer.
    """

    def read(value: Any, valid: Callable[[Any], Any]) -> Any:
        try:
            return valid(value)
        except ValidationError:
            return default()

    return WrapValidator(read)


#: What the receiver measured of a call. A caller records it and does nothing else with it.
MeasuredText = Annotated[str | None, readable_or(lambda: None)]
MeasuredFlag = Annotated[bool, readable_or(lambda: False)]
MeasuredStages = Annotated[list[dict[str, Any]], readable_or(list)]

#: What a caller compares before it removes something. A value that is absent or breaks its type is
#: none, and proves nothing. Strict, since Pydantic would read ``false`` as a zero, and 1 as true.
ProvedText = Annotated[str | None, Strict(), readable_or(lambda: None)]
ProvedCount = Annotated[int | None, Strict(), readable_or(lambda: None)]
ProvedFlag = Annotated[bool | None, Strict(), readable_or(lambda: None)]


class Lines(BaseModel):
    """The answer of a call that its receiver writes line by line while it works.

    What a line holds has no type: ``tests/unit/test_manager_turn_wire.py`` gives both sides the
    same recorded lines, and a check on reading would change what becomes of an incomplete one.
    """


class Bytes(BaseModel):
    """The answer of a call that its caller passes on as it arrives: a file, or a terminal's events.

    The contract does not say what the bytes hold, because neither caller reads them.
    """


class Facts(BaseModel):
    """What a refusal tells its caller besides its code: each field in the header its alias names.

    A field's type writes it as text and reads it back. One that is ``None`` has no header.
    """

    model_config = ConfigDict(validate_by_alias=True, validate_by_name=True)

    def headers(self) -> dict[str, str]:
        """The headers of the answer that carry the facts."""
        return self.model_dump(by_alias=True, exclude_none=True, warnings=False)

    @classmethod
    def read(cls, headers: Mapping[str, str]) -> Self | None:
        """The facts that ``headers`` carry; ``None`` if one is missing or does not fit its type."""
        names = [field.alias for field in cls.model_fields.values() if field.alias in headers]
        try:
            return cls.model_validate({name: headers[name] for name in names if name})
        except ValidationError:
            return None


@dataclass(frozen=True, slots=True)
class Refusal:
    """One way a receiver declines a call: a code for the caller, and the status it comes with.

    The code is in :data:`REFUSAL_HEADER`, and a sentence for a person in the answer's ``detail``.
    Neither repeats a value of the request, which can be a credential or a prompt.
    """

    code: str
    status: int
    #: What it tells besides, for the callers that act on it.
    facts: type[Facts] | None = None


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
    #: In the query of a GET, and in the body of any other call.
    request: type[Request]
    #: What a call with a body has in its query.
    in_query: type[BaseModel] = NoFields
    answer: type[Answer]
    #: The refusals of its own. Any receiver also answers 401 to a caller without its credential,
    #: 422 to a request that breaks its type, 500 when it fails and 503 while it stops, and none of
    #: those has a code.
    refusals: tuple[Refusal, ...] = ()
    #: What each of them can tell besides its own facts. A caller reads it also from an answer whose
    #: refusal it does not know.
    refusal_facts: type[Facts] | None = None
    #: Whether the receiver may start the container of the chat's sandbox to answer. The control
    #: plane counts a start for exactly these, when only the sending is left.
    may_start: bool = False
    #: The name of the places that the call takes, with the path's values filled in. The receiver
    #: works on a few calls of one name at a time. The control plane keeps the others back, so that
    #: they hold no connection. ``None`` for a call that waits for no place.
    places: str | None = None
    #: The most bytes of the answer that the caller reads, where its own limit is too low.
    largest_answer: int | None = None
    #: How long the caller waits for the answer, unless it has less time. ``None`` where the
    #: receiver has a deadline of its own, after which it refuses.
    timeout_s: float | None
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

    def query(self, request: Request, in_query: BaseModel | None = None) -> dict[str, Any] | None:
        """The query: the fields that are not ``None`` of a GET's ``request``, or of ``in_query``."""
        said = request if self.method == "GET" else in_query
        if said is None:
            return None
        return said.model_dump(mode="json", exclude_none=True, warnings=False) or None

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


def wrong_fields(broken: ValidationError) -> list[str]:
    """Which fields of an answer broke its type, and how, for a log: never what they held."""
    wrong = broken.errors(include_input=False, include_url=False, include_context=False)
    return [f"{'.'.join(map(str, e['loc']))}:{e['type']}" for e in wrong[:5]]
