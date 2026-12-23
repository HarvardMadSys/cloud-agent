"""A cached CLI name keeps its meaning when another capability disappears."""

import re

import pytest

from cloud_agent.mcp import protocol


@pytest.mark.parametrize(
    "pairs",
    [
        [("a__b", "c"), ("a", "b__c")],
        [("a_", "b"), ("a", "_b")],
        [("docs", "a.b"), ("docs", "a/b"), ("docs", "a_b")],
        [("docs", "x" * 70 + "a"), ("docs", "x" * 70 + "b")],
        [("a" * 70, "search"), ("a" * 71, "search")],
        [("docs", ""), ("docs", "tool")],
    ],
)
def test_names_are_independent_of_catalogue_order_and_membership(pairs):
    """Sanitizing, truncating and joining must not reassign another tool's name."""
    individually = {pair: protocol.presented_name(*pair) for pair in pairs}
    assert len(set(individually.values())) == len(pairs)
    for ordered in (pairs, list(reversed(pairs))):
        names = {}
        for pair in ordered:
            name = protocol.presented_name(*pair)
            names[name] = pair
            assert name == individually[pair]
            assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
            assert name == name.strip("_")
            assert len("mcp__session__" + name) <= 64


_ALIASES = ["github", "a__b", "a_", "mcp_h", "Docs.v2", "über", "x" * 70, ""]
_CAPABILITIES = ["get_issue", "b__c", "_b", "a.b", "", "x" * 70]


@pytest.mark.parametrize(
    ("alias", "capability"),
    [
        *((alias, "get_issue") for alias in _ALIASES),
        *(("github", capability) for capability in _CAPABILITIES[1:]),
        # Both parts at once: each separator, and nothing or too much on both sides.
        ("a__b", "b__c"),
        ("a_", "_b"),
        ("mcp_h", "b__c"),
        ("mcp_h", "_b"),
        ("x" * 70, "x" * 70),
        ("", ""),
    ],
)
def test_routing_never_rules_out_the_alias_that_presents_a_name(alias, capability):
    """A call is routed by resolving only the aliases that may present its name."""
    assert protocol.may_present(alias, protocol.presented_name(alias, capability))


def test_a_readable_name_rules_out_every_other_alias():
    """The common case resolves one binding, not all of them."""
    name = protocol.presented_name("docs", "search")
    assert protocol.may_present("docs", name)
    assert not protocol.may_present("github", name)
    assert not protocol.may_present("doc", name)
    assert not protocol.may_present("docs", "github__get_issue")


def test_a_routed_identity_keeps_only_the_bindings_that_may_present_its_name():
    """Everything else about the job is kept, and the identity itself is not changed."""
    bindings = [{"alias": "github"}, {"alias": "docs", "connection_id": 8}, {"alias": ""}]
    identity = {"job_id": "job-1", "user_id": "user-1", "mcp_bindings": bindings}

    narrowed = protocol.presenting(identity, protocol.presented_name("docs", "search"))

    assert narrowed == {**identity, "mcp_bindings": [{"alias": "docs", "connection_id": 8}]}
    assert identity["mcp_bindings"] == bindings
    assert protocol.presenting({"job_id": "job-1"}, "docs__search")["mcp_bindings"] == []


def test_common_short_names_keep_their_readable_form():
    """Existing ordinary names remain stable too."""
    assert protocol.presented_name("github", "get_issue") == "github__get_issue"


def test_a_literal_name_cannot_claim_the_generated_name_namespace():
    """A server cannot choose a literal that impersonates a hashed capability."""
    generated = protocol.presented_name("docs", "a.b")
    alias, _, tool = generated.partition("__")
    assert protocol.presented_name(alias, tool) != generated
