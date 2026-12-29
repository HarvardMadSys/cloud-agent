"""Models a deployment provides: prices, context sizes, notes and the relay's routes.

A provided connection lists what its provider lists for its key. Prices and context sizes come from
the same listing; they are recorded and shown, and limit nothing. See "Provided models" in
``docs/developer/operations.md``.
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

#: The key domain a provided connection's stored key and translator tokens derive under.
OPERATOR_CONNECTION_KEY_DOMAIN = b"cloud-agent/operator-model-connection-key/v1"

#: Money is whole millionths of a US dollar; a price is those per million tokens, so 2_800_000 is
#: $2.80 per million tokens.
MICROUSD_PER_USD = 1_000_000
TOKENS_PER_PRICE = 1_000_000
_MICRO = Decimal("0.000001")
#: Listed values above these are not believed.
_MAX_LISTED_USD = Decimal(1_000_000)
#: $0.001 per million tokens; a listed value under it may be in dollars per token.
_MIN_SHOWN_PRICE = 1_000
_MAX_LISTED_CONTEXT = 1_000_000_000
MAX_MODEL_DESCRIPTION_CHARS = 60


class ChargeOutcomeUnknown(Exception):
    """A charge's statement was sent and its outcome never came back.

    It may have been counted. Writing it again could count it twice, so it is
    reported instead of retried. Any other failure of
    ``Storage.operator_models.record_operator_request`` wrote nothing.
    """


@dataclass(frozen=True)
class ModelPrices:
    """What one provided model costs, in micro-dollars per million tokens."""

    input: int
    output: int
    #: ``None`` charges cache reads (or writes) at ``input``.
    cache_read: int | None = None
    cache_write: int | None = None


def model_prices(terms: Mapping[str, Any] | None) -> ModelPrices | None:
    """The prices in a model's stored terms, if any."""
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

    Computed step for step as the gateway does, in floating-point dollars and then rounded half up,
    so the two agree to the micro-dollar; ``tests/unit/test_cost_matches_gateway.py`` holds them to
    that. Cache tokens are taken out of ``usage.prompt`` only where the model prices them apart.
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

    Read as hybridInference gateways list them, in US dollars per million tokens. A price above zero
    too small to keep gives none, as it would read as free. A cache price of zero is no cache price.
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
    """Dollars per million tokens in micro-dollars; ``None`` if unreadable or rounded to zero."""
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

    Neither when one is above zero and under ``_MIN_SHOWN_PRICE``: its unit is not guessed.
    """
    if prices is None:
        return None
    if any(0 < price < _MIN_SHOWN_PRICE for price in (prices.input, prices.output)):
        return None
    return {"input_price": prices.input, "output_price": prices.output}


def listed_context_length(value: Any) -> int | None:
    """A model's context size in tokens as its provider's listing gives it, or ``None``."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        tokens = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    if not tokens.is_finite() or not 1 <= tokens <= _MAX_LISTED_CONTEXT or tokens % 1:
        return None
    return int(tokens)


#: What listings call the size, OpenRouter's name first, then Groq's, vLLM's and Mistral's.
_CONTEXT_LENGTH_FIELDS = (
    "context_length",
    "context_window",
    "max_model_len",
    "max_context_length",
)


def entry_context_length(entry: Mapping[str, Any]) -> int | None:
    """The context size in tokens that one ``/models`` entry gives, under any known name."""
    sizes = (listed_context_length(entry.get(field)) for field in _CONTEXT_LENGTH_FIELDS)
    return next((size for size in sizes if size is not None), None)


def first_usable_model(models: list[str], runtimes: Mapping[str, list[str]]) -> str | None:
    """Where a new owner starts on a connection: its first model an agent can use."""
    return next((model for model in models if runtimes.get(model)), None)


class ModelNoteInvalid(ValueError):
    """A model's description is not one short line of text."""


def clean_model_description(value: str) -> str:
    """A model's description as owners read it: one line, trimmed, possibly empty."""
    text = " ".join(value.split())
    if len(text) > MAX_MODEL_DESCRIPTION_CHARS:
        raise ModelNoteInvalid(
            f"A model's description is at most {MAX_MODEL_DESCRIPTION_CHARS} characters."
        )
    # Format characters show nothing or reorder what is around them.
    if any(unicodedata.category(character) in {"Cc", "Cf"} for character in text):
        raise ModelNoteInvalid("A model's description cannot contain control characters.")
    return text


def model_notes(notes: Mapping[str, Any] | None, models: list[str]) -> dict[str, dict[str, Any]]:
    """The notes on ``models``, in their order, leaving out those that say nothing."""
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

    #: Its body names the model, and what it used is recorded for its owner.
    inference: bool
    #: Anthropic's API takes the key as ``x-api-key``; any other as a bearer token.
    anthropic: bool
    #: The API an answer is read as (``domain.model_usage``); empty where nothing is recorded.
    api: str = ""
    #: The query parameters taken, each with the pattern its value must match whole.
    query: tuple[tuple[str, str], ...] = ()
    #: Counts an inference call's tokens: the body names the model, and nothing is recorded.
    counts_tokens: bool = False
    #: Under a Base URL ending ``/v1``, OpenAI's and Anthropic's listings are one path. The key goes
    #: there the way the client carried its placeholder.
    either_api: bool = False

    @property
    def names_model(self) -> bool:
        """Whether the request's body names the model it is for, which the relay checks.

        A token count too: a gateway may route it by a ``fallbacks`` field as readily.
        """
        return self.inference or self.counts_tokens


#: The query parameters the pinned agent CLIs send (2026-12); add here what a new CLI sends. A
#: gateway may read any other as an instruction: a LiteLLM proxy takes a ``model`` there over the
#: one the relay admitted from the body.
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
        super().__init__(parameter)
        self.parameter = parameter


def relay_route(base_url: str, method: str, raw_path: str) -> RelayRoute | None:
    """The route for ``method`` on ``raw_path`` under a connection, or ``None``.

    ``raw_path`` is as the client sent it, undecoded and without its query, and must equal a listed
    path byte for byte: a prefix match would open whatever else the provider serves there.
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
    # Under a Base URL ending ``/v1`` this is either API's listing.
    listing = ("GET", f"{anthropic}/v1/models")
    shared = listing in routes
    routes[listing] = RelayRoute(False, anthropic=not shared, query=_LISTING, either_api=shared)
    return routes.get((method.upper(), raw_path))


def relay_query(route: RelayRoute, query: str) -> str:
    """The query the relay forwards on ``route``, rebuilt from ``query``; or refuse.

    A repeat is refused because a gateway may read the first where this reads the last. It is
    written out again, so the provider reads exactly what was checked.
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
