"""Models a deployment provides: prices, context sizes, notes, the relay's route list and the first model.

Pure rules, no I/O. A *provided* (operator) connection has the fields an
owner's connection has, so the same predicate decides which agents run which
model (``domain.model_connections.require_usable``). What is its own lives
here:

**Its models are its key's.** The connection lists what its provider lists
for its key, so the provider decides which models the deployment offers. The
first of them an agent can use is where a new owner starts.

**Prices, for the usage table and for owners choosing.** A request's tokens are recorded with what
they cost at its model's prices: input, output and, where the provider prices
them apart, tokens read from and written to its prompt cache, each in
millionths of a US dollar per million tokens. They are the prices the
provider's model listing gives; a model it gives none for is recorded by its
tokens alone. Nothing is limited by them: the provider's own budget on the
key is what caps spending. The composer's Model menu shows owners the input
and output prices, which the deployment pays, and never the cache prices.

**Context sizes, for owners choosing.** The tokens the same listing says a
model takes (``context_length``), shown beside the prices. Nothing is limited
by it, and an agent may hold a model to a smaller window. A model the listing
gives none for has none.

**Notes, for owners choosing.** An administrator may describe each model in
a few words and recommend some, which the composer's Model menu shows beside
it. Nothing about a model comes from anywhere but its provider's listing and
its note: a model with neither is shown by its id alone.

**The relay's routes.** The model relay forwards exactly the inference and
listing paths an agent CLI calls under the connection's Base URL, matched
whole, and nothing else under that prefix; and of a request's query, only the
parameters those CLIs send on that path. A request whose body names a model,
an inference call or a count of one's tokens, is checked for that model.

See "Provided models" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from cloud_agent.domain.model_usage import CHAT, MESSAGES, RESPONSES, TokenUsage
from cloud_agent_shared.model_connections import anthropic_base_url

#: The domain the stored key of a provided connection is encrypted under, and
#: its members' translator tokens are derived under, from the settings root key.
OPERATOR_CONNECTION_KEY_DOMAIN = b"cloud-agent/operator-model-connection-key/v1"

#: Money is kept in whole millionths of a US dollar, and a price in those per
#: million tokens: 2_800_000 is $2.80 per million tokens. A request's cost is
#: rounded half up to the nearest millionth, as the gateway's cost counters
#: round each request.
MICROUSD_PER_USD = 1_000_000
TOKENS_PER_PRICE = 1_000_000
_MICRO = Decimal("0.000001")
#: The dearest price a listing is believed: a million dollars per million tokens.
_MAX_LISTED_USD = Decimal(1_000_000)
#: The lowest price above zero owners are shown: $0.001 per million tokens. A
#: listed value under it may be in dollars per token, as some gateways list.
_MIN_SHOWN_PRICE = 1_000
#: The largest context size a listing is believed: a billion tokens.
_MAX_LISTED_CONTEXT = 1_000_000_000
#: The longest description an administrator may give a provided model: a few
#: words ("Fast", "Strongest for large changes"), shown under it in the
#: composer's Model menu.
MAX_MODEL_DESCRIPTION_CHARS = 60


@dataclass(frozen=True)
class ModelPrices:
    """What one provided model costs, in micro-dollars per million tokens."""

    input: int
    output: int
    #: ``None`` charges tokens read from the provider's cache at ``input``.
    cache_read: int | None = None
    #: ``None`` charges tokens written to the provider's cache at ``input``.
    cache_write: int | None = None


def model_prices(terms: Mapping[str, Any] | None) -> ModelPrices | None:
    """The prices in a model's stored terms; ``None`` while it has none."""
    if terms is None or terms.get("input_price") is None or terms.get("output_price") is None:
        return None
    return ModelPrices(
        input=int(terms["input_price"]),
        output=int(terms["output_price"]),
        cache_read=_price(terms.get("cache_read_price")),
        cache_write=_price(terms.get("cache_write_price")),
    )


def _price(value: Any) -> int | None:
    return int(value) if value else None


def request_cost(prices: ModelPrices, usage: TokenUsage) -> int:
    """What a request cost, in micro-dollars: what the gateway records for it.

    ``usage.prompt`` counts every input token. Tokens read from or written to
    the provider's cache are taken out of it and charged at their own price
    only where the model has one; otherwise they stay in it, at the input
    price.

    Computed as the gateway computes it, step for step: in floating-point
    dollars (``serving.storage.utils.calculate_cost``), then rounded half up
    to a millionth (``serving.spend_ledger.counted_amount``). A price kept in
    micro-dollars divides to the same float the gateway parses from its
    catalog's text, so the two agree to the micro-dollar, even where the
    exact cost is half of one and the float lands a hair below it.
    ``tests/unit/test_cost_matches_gateway.py`` holds them to that.
    """
    input_price = prices.input / MICROUSD_PER_USD
    output_price = prices.output / MICROUSD_PER_USD
    read_price = (prices.cache_read or 0) / MICROUSD_PER_USD
    write_price = (prices.cache_write or 0) / MICROUSD_PER_USD
    plain = float(usage.prompt)
    if read_price > 0:
        plain -= usage.cache_read
    if write_price > 0:
        plain -= usage.cache_write
    plain = max(plain, 0.0)
    cost = (
        (plain * input_price / TOKENS_PER_PRICE)
        + (usage.output * output_price / TOKENS_PER_PRICE)
        + (usage.cache_read * read_price / TOKENS_PER_PRICE)
        + (usage.cache_write * write_price / TOKENS_PER_PRICE)
    )
    return int(Decimal(cost).quantize(_MICRO, rounding=ROUND_HALF_UP) * MICROUSD_PER_USD)


def listed_prices(pricing: Any) -> ModelPrices | None:
    """A model's prices as its provider's listing gives them; ``None`` when it gives none.

    Read the way an inference gateway in the hybridInference family lists
    them: ``pricing`` with ``prompt``, ``completion`` and, optionally,
    ``input_cache_reads`` and ``input_cache_writes``, each in US dollars per
    million tokens, as text or a number. A listing without both of the first
    two, or with a value that is not a non-negative number, gives none, and so
    does one with a price above zero too small to keep, which would otherwise
    read as free. A cache price of zero is no cache price, as the gateway
    reads it.
    """
    if not isinstance(pricing, dict):
        return None
    prompt = _listed_usd(pricing.get("prompt"))
    completion = _listed_usd(pricing.get("completion"))
    if prompt is None or completion is None:
        return None
    return ModelPrices(
        input=prompt,
        output=completion,
        cache_read=_listed_usd(pricing.get("input_cache_reads")) or None,
        cache_write=_listed_usd(pricing.get("input_cache_writes")) or None,
    )


def _listed_usd(value: Any) -> int | None:
    """Dollars per million tokens as micro-dollars per million tokens.

    ``None`` if unreadable, or if a price above zero would round to zero.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        dollars = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    if not dollars.is_finite() or dollars < 0 or dollars > _MAX_LISTED_USD:
        return None
    kept = int((dollars * MICROUSD_PER_USD).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return None if kept == 0 and dollars > 0 else kept


def shown_prices(prices: ModelPrices | None) -> dict[str, int] | None:
    """The input and output prices owners read for a model, or ``None`` for neither.

    Neither when one of them is above zero and under ``_MIN_SHOWN_PRICE``: its
    listing may count dollars per token, and its unit is not guessed. Zero is
    a price of nothing in either unit.
    """
    if prices is None:
        return None
    if any(0 < price < _MIN_SHOWN_PRICE for price in (prices.input, prices.output)):
        return None
    return {"input_price": prices.input, "output_price": prices.output}


def listed_context_length(value: Any) -> int | None:
    """A model's context size in tokens as its provider's listing gives it, or ``None``.

    ``context_length`` as an inference gateway lists it: a positive whole
    number, as text or a number. Anything else, zero included, gives none.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        tokens = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    if not tokens.is_finite() or not 1 <= tokens <= _MAX_LISTED_CONTEXT or tokens % 1:
        return None
    return int(tokens)


def first_usable_model(models: list[str], runtimes: Mapping[str, list[str]]) -> str | None:
    """Where a new owner starts on a connection: its first model an agent can use."""
    return next((model for model in models if runtimes.get(model)), None)


class ModelNoteInvalid(ValueError):
    """A model's description is not one short line of text."""


def clean_model_description(value: str) -> str:
    """A model's description as owners read it: one line, trimmed, a few words at most.

    Empty is allowed: the model then has no description.
    """
    text = " ".join(value.split())
    if len(text) > MAX_MODEL_DESCRIPTION_CHARS:
        raise ModelNoteInvalid(
            f"A model's description is at most {MAX_MODEL_DESCRIPTION_CHARS} characters."
        )
    # Control (Cc) and format (Cf) characters: the latter, such as a zero-width
    # space or a bidi override, show nothing or reorder what is around them.
    if any(unicodedata.category(character) in {"Cc", "Cf"} for character in text):
        raise ModelNoteInvalid("A model's description cannot contain control characters.")
    return text


def model_notes(notes: Mapping[str, Any] | None, models: list[str]) -> dict[str, dict[str, Any]]:
    """The notes on ``models``, in their order, as stored and answered.

    Each is ``{"description": str, "recommended": bool}``. A model the list
    does not name has none, and neither has one whose note says nothing: no
    description and not recommended.
    """
    found: dict[str, dict[str, Any]] = {}
    for model in models:
        note = (notes or {}).get(model)
        if not isinstance(note, Mapping):
            continue
        description = str(note.get("description") or "")
        recommended = note.get("recommended") is True
        if description or recommended:
            found[model] = {"description": description, "recommended": recommended}
    return found


@dataclass(frozen=True)
class RelayRoute:
    """One path the model relay forwards."""

    #: Whether the request is an inference call: its body names the model, and
    #: what it used is recorded for its owner.
    inference: bool
    #: Whether the path is Anthropic's API, which takes the key as
    #: ``x-api-key``; any other takes it as a bearer token.
    anthropic: bool
    #: The inference API an answer on this path is read as
    #: (``domain.model_usage``); empty where nothing is recorded.
    api: str = ""
    #: The query parameters an agent CLI sends on this path, each with the
    #: pattern its value must match whole (:func:`relay_query`).
    query: tuple[tuple[str, str], ...] = ()
    #: Whether the request counts the tokens of an inference call it describes.
    #: Its body names the model as an inference call's does, and nothing is
    #: recorded for it.
    counts_tokens: bool = False
    #: Whether the path is both APIs' listing: under a Base URL ending ``/v1``,
    #: OpenAI's ``…/models`` and Anthropic's ``…/v1/models`` are one path. The
    #: key goes there the way the client carried its placeholder, as each CLI
    #: lists: ``x-api-key`` from Claude Code, a bearer token from an OpenAI
    #: client. A connection check asks that listing both ways.
    either_api: bool = False

    @property
    def names_model(self) -> bool:
        """Whether the request's body names the model it is for, which the relay checks.

        A count of tokens is checked as an inference call is: it goes out with
        the same key, and a gateway may route it by a ``fallbacks`` field as
        readily.
        """
        return self.inference or self.counts_tokens


#: The query parameters the agent CLIs send on the relay's paths, with the
#: values they send. Anthropic's SDK marks each beta endpoint it calls with
#: ``beta=true``, which Claude Code sends on ``/v1/messages`` and
#: ``count_tokens``. A listing may carry Claude Code's gateway discovery's
#: ``limit=1000``, and the SDK's paging, ``after_id`` and ``before_id``, beside
#: ``beta``. Codex, OpenCode, Kilo and pi send none (as the pinned CLIs did in
#: 2026-12). A gateway may read any other parameter as an instruction: a
#: LiteLLM proxy takes a ``model`` there over the one the relay admitted from
#: the body. A CLI that starts sending another one belongs here.
_BETA = (("beta", "true"),)
_LISTED_ID = r"[A-Za-z0-9._:@/+-]{1,256}"
_LISTING = (
    *_BETA,
    ("limit", r"[1-9][0-9]{0,3}"),
    ("after_id", _LISTED_ID),
    ("before_id", _LISTED_ID),
)


class RelayQueryRefused(ValueError):
    """A request's query names a parameter its path does not take, or a value it does not."""

    def __init__(self, parameter: str) -> None:
        """Name the first ``parameter`` that is refused."""
        super().__init__(parameter)
        self.parameter = parameter


def relay_route(base_url: str, method: str, raw_path: str) -> RelayRoute | None:
    """The route for ``method`` on ``raw_path`` under a connection, or ``None``.

    ``raw_path`` is the path exactly as the client sent it, undecoded and
    without its query. It must equal one of the listed paths byte for byte, so
    an escaped or dot-segment spelling of another path matches nothing. A
    prefix match would also open whatever else the provider serves under the
    same prefix, such as stored responses.
    """
    openai = urlsplit(base_url).path.rstrip("/")
    anthropic = urlsplit(anthropic_base_url(base_url)).path.rstrip("/")
    routes: dict[tuple[str, str], RelayRoute] = {
        ("POST", f"{openai}/chat/completions"): RelayRoute(True, anthropic=False, api=CHAT),
        ("POST", f"{openai}/responses"): RelayRoute(True, anthropic=False, api=RESPONSES),
        ("GET", f"{openai}/models"): RelayRoute(False, anthropic=False, query=_LISTING),
        ("POST", f"{anthropic}/v1/messages"): RelayRoute(
            True, anthropic=True, api=MESSAGES, query=_BETA
        ),
        ("POST", f"{anthropic}/v1/messages/count_tokens"): RelayRoute(
            inference=False, anthropic=True, query=_BETA, counts_tokens=True
        ),
    }
    # Claude Code and an OpenAI client both list ``…/v1/models``; where the two
    # spellings are one path, it is either API's listing.
    listing = ("GET", f"{anthropic}/v1/models")
    shared = listing in routes
    routes[listing] = RelayRoute(False, anthropic=not shared, query=_LISTING, either_api=shared)
    return routes.get((method.upper(), raw_path))


def relay_query(route: RelayRoute, query: str) -> str:
    """The query the relay forwards on ``route``, rebuilt from ``query``; or refuse.

    ``query`` is the request's query string as sent. Each of its parameters
    must be one ``route`` takes, given once, with a value its pattern matches
    whole; :class:`RelayQueryRefused` names the first that is not. A repeat is
    refused because a gateway may read the first where this reads the last.
    The query forwarded is written here from the values read, so the provider
    reads exactly what was checked, however the request spelled it.
    """
    accepted = dict(route.query)
    read: dict[str, str] = {}
    for name, value in parse_qsl(query, keep_blank_values=True):
        pattern = accepted.get(name)
        if pattern is None or name in read or re.fullmatch(pattern, value) is None:
            raise RelayQueryRefused(name)
        read[name] = value
    return urlencode(list(read.items()))


def is_messages_path(raw_path: str) -> bool:
    """Whether a path the relay refuses outright looks like an Anthropic call."""
    return "/messages" in raw_path


__all__ = [
    "MAX_MODEL_DESCRIPTION_CHARS",
    "MICROUSD_PER_USD",
    "OPERATOR_CONNECTION_KEY_DOMAIN",
    "TOKENS_PER_PRICE",
    "ModelNoteInvalid",
    "ModelPrices",
    "RelayQueryRefused",
    "RelayRoute",
    "clean_model_description",
    "first_usable_model",
    "is_messages_path",
    "listed_context_length",
    "listed_prices",
    "model_notes",
    "model_prices",
    "relay_query",
    "relay_route",
    "request_cost",
    "shown_prices",
]
