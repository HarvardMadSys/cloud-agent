"""Models a deployment provides: budgets, prices, the relay's route list, the owner tag."""

from __future__ import annotations

import json

import pytest

from cloud_agent.domain.model_usage import CHAT, MESSAGES, RESPONSES, TokenUsage, UsageReader
from cloud_agent.domain.operator_models import (
    ModelNoteInvalid,
    ModelPrices,
    RelayQueryRefused,
    RelayRoute,
    clean_model_description,
    entry_context_length,
    first_usable_model,
    listed_context_length,
    listed_prices,
    model_prices,
    relay_query,
    relay_route,
    request_cost,
    shown_prices,
)


@pytest.mark.parametrize(
    ("pricing", "prices"),
    [
        # As hybridInference lists them: US dollars per million tokens, as text.
        (
            {"prompt": "2.8", "completion": "8.8", "input_cache_reads": "0.8"},
            ModelPrices(input=2_800_000, output=8_800_000, cache_read=800_000),
        ),
        # A free model is still a priced one.
        ({"prompt": "0", "completion": "0"}, ModelPrices(input=0, output=0)),
        # A cache price of zero is no cache price: those tokens stay at the input price.
        (
            {"prompt": "0.3", "completion": "1", "input_cache_reads": "0", "input_cache_writes": 0},
            ModelPrices(input=300_000, output=1_000_000),
        ),
        # Rounded half up to a micro-dollar per million tokens.
        ({"prompt": "0.0000005", "completion": "1"}, ModelPrices(input=1, output=1_000_000)),
        # An unreadable cache price is dropped, not the model's prices.
        (
            {"prompt": "1", "completion": "2", "input_cache_reads": "cheap"},
            ModelPrices(input=1_000_000, output=2_000_000),
        ),
    ],
)
def test_a_listing_gives_prices_in_dollars_per_million_tokens(pricing, prices) -> None:
    assert listed_prices(pricing) == prices


@pytest.mark.parametrize(
    "pricing",
    [
        None,
        {"prompt": "1"},
        {"prompt": "-1", "completion": "1"},
        {"prompt": "nan", "completion": "1"},
        {"prompt": "1e7", "completion": "1"},
        {"prompt": True, "completion": "1"},
        {"prompt": "one", "completion": "1"},
        # Too small to keep in whole micro-dollars: not listed, never free.
        {"prompt": "0.0000004", "completion": "1"},
    ],
)
def test_a_listing_without_two_readable_prices_gives_none(pricing) -> None:
    assert listed_prices(pricing) is None


@pytest.mark.parametrize(
    ("pricing", "shown"),
    [
        # Dollars per token, as some gateways list: a $3 and $15 model.
        ({"prompt": "0.000003", "completion": "0.000015"}, None),
        # One doubtful price leaves out both.
        ({"prompt": "0.000999", "completion": "1.2"}, None),
        ({"prompt": "0", "completion": "0.000015"}, None),
        ({"prompt": "0.001", "completion": "1.2"}, (1_000, 1_200_000)),
        # Zero is a price in either unit, alone or beside one that is not.
        ({"prompt": "0", "completion": "0"}, (0, 0)),
        ({"prompt": "0", "completion": "1.2"}, (0, 1_200_000)),
    ],
)
def test_owners_are_shown_no_price_whose_unit_is_in_doubt(pricing, shown) -> None:
    prices = listed_prices(pricing)
    # Still kept for the administrator and the usage table.
    assert prices is not None
    assert shown_prices(prices) == (
        None if shown is None else {"input_price": shown[0], "output_price": shown[1]}
    )
    assert shown_prices(None) is None


@pytest.mark.parametrize(
    ("listed", "tokens"),
    [
        (200_000, 200_000),
        ("131072", 131_072),
        (1_000_000_000, 1_000_000_000),
        # Not a size in whole tokens a model could take: none, never a guess.
        (None, None),
        (0, None),
        ("1e-999999999", None),
        (1, 1),
        (-1, None),
        (True, None),
        (8192.5, None),
        ("200k", None),
        (float("inf"), None),
        (1_000_000_001, None),
        ({"tokens": 1}, None),
    ],
)
def test_a_listing_gives_a_context_size_in_whole_tokens(listed, tokens) -> None:
    assert listed_context_length(listed) == tokens


@pytest.mark.parametrize(
    ("entry", "tokens"),
    [
        ({"context_length": 65_536}, 65_536),
        ({"context_window": 131_072}, 131_072),
        ({"max_model_len": 32_768}, 32_768),
        ({"max_context_length": "262144"}, 262_144),
        # An unreadable size does not hide one under another name.
        ({"context_length": None, "max_model_len": 32_768}, 32_768),
        ({"context_length": 65_536, "max_context_length": 262_144}, 65_536),
        ({"max_output_length": 4_096}, None),
        ({}, None),
    ],
)
def test_a_listing_may_give_the_context_size_under_any_known_name(entry, tokens) -> None:
    assert entry_context_length(entry) == tokens


def test_a_new_owner_starts_on_the_first_model_an_agent_can_use() -> None:
    runtimes = {"b": ["codex"], "c": ["claude", "codex"]}
    assert first_usable_model(["a", "b", "c"], runtimes) == "b"
    assert first_usable_model(["c", "b"], runtimes) == "c"
    assert first_usable_model(["a"], {"a": []}) is None
    assert first_usable_model([], runtimes) is None


def test_stored_terms_without_both_prices_have_none() -> None:
    assert model_prices(None) is None
    assert model_prices({"input_price": 1, "output_price": None}) is None
    assert model_prices({"input_price": None, "output_price": 1}) is None
    assert model_prices({"input_price": 0, "output_price": 0}) == ModelPrices(input=0, output=0)
    assert model_prices(
        {
            "input_price": 2_800_000,
            "output_price": 8_800_000,
            "cache_read_price": 800_000,
            "cache_write_price": None,
        }
    ) == ModelPrices(input=2_800_000, output=8_800_000, cache_read=800_000, cache_write=None)


def test_cache_tokens_with_a_price_of_their_own_are_charged_at_it() -> None:
    prices = ModelPrices(input=1_000_000, output=0, cache_read=100_000, cache_write=1_250_000)
    usage = TokenUsage(prompt=1_000_000, cache_read=400_000, cache_write=100_000)
    # 500k plain at $1, 400k read at $0.10, 100k written at $1.25.
    assert request_cost(prices, usage) == 500_000 + 40_000 + 125_000
    # Without them, every input token is plain.
    assert request_cost(ModelPrices(input=1_000_000, output=0), usage) == 1_000_000


def _usd(price: str) -> int:
    """A price as the gateway's catalog writes it, in micro-dollars per million tokens."""
    whole, _, fraction = price.partition(".")
    return int(whole) * 1_000_000 + int((fraction + "000000")[:6])


def _catalog(pricing: dict[str, str]) -> ModelPrices:
    """A gateway catalog's ``pricing``, where a cache price of 0 means the input price."""
    return ModelPrices(
        input=_usd(pricing["prompt"]),
        output=_usd(pricing["completion"]),
        cache_read=_usd(pricing.get("input_cache_reads", "0")) or None,
        cache_write=_usd(pricing.get("input_cache_writes", "0")) or None,
    )


#: The gateway's own cost cases (hybridInference ``tests/unit/storage/test_cost_calculation.py``):
#: an answer's usage record, the model's catalog pricing, and what the gateway
#: counts, as it stores it, in micro-dollars.
_GATEWAY_CASES = [
    pytest.param(
        CHAT,
        {
            "prompt_tokens": 6000,
            "completion_tokens": 500,
            "reasoning_tokens": 200,
            "total_tokens": 6700,
            "cache_read_tokens": 5000,
        },
        {"prompt": "0.28", "completion": "0.42", "input_cache_reads": "0.028"},
        714,
        id="cache-and-reasoning-on-top",
    ),
    pytest.param(
        CHAT,
        {
            "prompt_tokens": 6000,
            "completion_tokens": 700,
            "reasoning_tokens": 200,
            "total_tokens": 6700,
            "cache_read_tokens": 5000,
        },
        {"prompt": "0.28", "completion": "0.42", "input_cache_reads": "0.028"},
        714,
        id="reasoning-included-is-not-billed-twice",
    ),
    pytest.param(
        CHAT,
        {"prompt_tokens": 1000, "completion_tokens": 100, "reasoning_tokens": 500},
        {"prompt": "0.5", "completion": "2.0"},
        1700,
        id="reasoning-without-a-total",
    ),
    pytest.param(
        MESSAGES,
        {
            "input_tokens": 21,
            "cache_read_input_tokens": 100,
            "cache_creation_input_tokens": 50,
            "output_tokens": 30,
        },
        {
            "prompt": "3.0",
            "completion": "15.0",
            "input_cache_reads": "0.30",
            "input_cache_writes": "3.75",
        },
        731,
        id="anthropic-disjoint-input",
    ),
    pytest.param(
        CHAT,
        {
            "prompt_tokens": 1000,
            "prompt_cache_hit_tokens": 800,
            "prompt_cache_miss_tokens": 200,
            "completion_tokens": 50,
        },
        {"prompt": "0.27", "completion": "1.10", "input_cache_reads": "0.07"},
        165,
        id="deepseek-cache-hits",
    ),
    # The record the gateway itself answers with (``Usage.to_dict``): every
    # name it gives the cached tokens, and reasoning beside the counts.
    pytest.param(
        CHAT,
        {
            "prompt_tokens": 6000,
            "completion_tokens": 700,
            "total_tokens": 6700,
            "reasoning_tokens": 200,
            "cache_read_tokens": 5000,
            "cached_tokens": 5000,
            "prompt_tokens_details": {"cached_tokens": 5000},
        },
        {"prompt": "0.28", "completion": "0.42", "input_cache_reads": "0.028"},
        714,
        id="the-gateways-own-answer",
    ),
]


@pytest.mark.parametrize(("api", "usage", "pricing", "cost"), _GATEWAY_CASES)
def test_a_request_costs_what_the_gateway_would_count(api, usage, pricing, cost) -> None:
    reader = UsageReader(api, content_type="application/json")
    reader.feed(json.dumps({"usage": usage}).encode())
    used = reader.usage()
    assert used is not None and not reader.billed(0)[1]
    assert request_cost(_catalog(pricing), used) == cost


@pytest.mark.parametrize(
    ("base_url", "method", "path", "inference", "anthropic"),
    [
        ("https://p.example/v1", "POST", "/v1/chat/completions", True, False),
        # One trailing /v1 is dropped for Anthropic Messages, as the CLI's SDK appends its own.
        ("https://p.example/v1", "POST", "/v1/messages", True, True),
        ("https://p.example/v1", "POST", "/v1/messages/count_tokens", False, True),
        ("https://p.example/api/v1", "POST", "/api/v1/messages", True, True),
        ("https://p.example/anthropic", "POST", "/anthropic/v1/messages", True, True),
        ("https://p.example", "POST", "/chat/completions", True, False),
        ("https://p.example", "POST", "/v1/messages", True, True),
    ],
)
def test_the_relay_forwards_the_paths_an_agent_cli_calls(
    base_url, method, path, inference, anthropic
) -> None:
    route = relay_route(base_url, method, path)
    assert route is not None
    assert (route.inference, route.anthropic) == (inference, anthropic)


@pytest.mark.parametrize(
    ("base_url", "path", "either_api", "anthropic"),
    [
        # A Base URL ending /v1 makes OpenAI's listing and Anthropic's one path.
        ("https://p.example/v1", "/v1/models", True, False),
        ("https://p.example/anthropic", "/anthropic/models", False, False),
        ("https://p.example/anthropic", "/anthropic/v1/models", False, True),
        ("https://p.example", "/v1/models", False, True),
    ],
)
def test_the_listing_both_apis_share_is_either_apis(base_url, path, either_api, anthropic) -> None:
    route = relay_route(base_url, "GET", path)
    assert route is not None
    assert (route.either_api, route.anthropic) == (either_api, anthropic)
    assert {name for name, _ in route.query} == {"beta", "limit", "after_id", "before_id"}


def test_an_inference_route_names_the_api_its_answer_is_read_as() -> None:
    base = "https://p.example/v1"
    apis = {
        "/v1/chat/completions": CHAT,
        "/v1/responses": RESPONSES,
        "/v1/messages": MESSAGES,
    }
    for path, api in apis.items():
        route = relay_route(base, "POST", path)
        assert route is not None and route.api == api
    # What is not charged is not read.
    for method, path in (("GET", "/v1/models"), ("POST", "/v1/messages/count_tokens")):
        route = relay_route(base, method, path)
        assert route is not None and route.api == ""


@pytest.mark.parametrize(
    ("method", "path", "names_model"),
    [
        ("POST", "/v1/chat/completions", True),
        # Not an inference call, but its body names the model it counts for.
        ("POST", "/v1/messages/count_tokens", True),
        ("GET", "/v1/models", False),
    ],
)
def test_a_route_whose_body_names_a_model_has_it_checked(method, path, names_model) -> None:
    route = relay_route("https://p.example/v1", method, path)
    assert route is not None and route.names_model is names_model
    assert route.counts_tokens is path.endswith("/count_tokens")


@pytest.mark.parametrize(
    ("method", "path"),
    [
        # Whatever else the provider serves under the same prefix.
        ("GET", "/v1/responses/resp_123"),
        ("DELETE", "/v1/responses"),
        # Another spelling of a listed path is another path here.
        ("POST", "/v1/x/../chat/completions"),
        ("POST", "/v1/chat%2Fcompletions"),
        # A path of another connection's shape.
        ("POST", "/api/v1/chat/completions"),
    ],
)
def test_the_relay_forwards_nothing_else(method, path) -> None:
    assert relay_route("https://p.example/v1", method, path) is None


def _route(method: str, path: str) -> RelayRoute:
    route = relay_route("https://p.example/v1", method, path)
    assert route is not None
    return route


@pytest.mark.parametrize(
    ("method", "path", "query", "forwarded"),
    [
        ("POST", "/v1/chat/completions", "", ""),
        ("POST", "/v1/messages", "beta=true", "beta=true"),
        ("GET", "/v1/models", "beta=true&after_id=m%2F1", "beta=true&after_id=m%2F1"),
        # Rewritten from the values read: the escapes are the relay's own.
        ("POST", "/v1/messages", "b%65ta=t%72ue", "beta=true"),
        ("GET", "/v1/models", "limit=%31%30", "limit=10"),
        # Nothing between separators is nothing.
        ("POST", "/v1/messages", "&beta=true&", "beta=true"),
    ],
)
def test_the_relay_forwards_the_query_an_agent_cli_sends(method, path, query, forwarded) -> None:
    assert relay_query(_route(method, path), query) == forwarded


@pytest.mark.parametrize(
    ("method", "path", "query", "refused"),
    [
        ("POST", "/v1/chat/completions", "model=m9", "model"),
        ("POST", "/v1/chat/completions", "beta=true", "beta"),
        ("POST", "/v1/messages", "beta=true&model=m9", "model"),
        ("POST", "/v1/messages", "beta=true&beta=true", "beta"),
        ("POST", "/v1/messages", "beta=1", "beta"),
        ("POST", "/v1/messages", "=true", ""),
        ("POST", "/v1/messages", "beta=true;model=m9", "beta"),
        ("POST", "/v1/messages", "BETA=true", "BETA"),
        ("GET", "/v1/models", "limit=0", "limit"),
        ("GET", "/v1/models", "limit=10000", "limit"),
        ("GET", "/v1/models", "after_id=" + "m" * 257, "after_id"),
        ("GET", "/v1/models", "after_id=m%0A1", "after_id"),
    ],
)
def test_the_relay_refuses_any_other_query(method, path, query, refused) -> None:
    with pytest.raises(RelayQueryRefused) as raised:
        relay_query(_route(method, path), query)
    assert raised.value.parameter == refused


@pytest.mark.parametrize("text", ["\u200b", "Fast\u202eEvil", "a\u2066b", "a\u0007b"])
def test_a_description_with_control_or_format_characters_is_refused(text) -> None:
    with pytest.raises(ModelNoteInvalid):
        clean_model_description(text)


def test_a_description_is_one_trimmed_line() -> None:
    assert clean_model_description("  Fast,\n for  edits ") == "Fast, for edits"
