"""URI template operators, encoded boundaries and bounded matching."""

import pytest
from uritemplate import URITemplate

from cloud_agent.mcp import resource_template_values, resource_templates
from cloud_agent.mcp.resource_template_values import MatchBudget, TemplateMatchLimit
from cloud_agent.mcp.resources import resource_uri, scope_resource_result, split_resource_uri


def matches_resource_template(template, uri):
    return resource_templates.matches_resource_template(template, uri, MatchBudget())


@pytest.mark.parametrize(
    "template,uri",
    [
        ("repo://files/{path}", "repo://files/README%20notes.md"),
        ("repo://files/{path}", "repo://files/a%2Fb"),
        ("repo://files/{+path}", "repo://files/a/b?revision=main"),
        ("repo://files{/path*}", "repo://files/a/b/c"),
        ("repo://files{/path*}/end", "repo://files/a/b/end"),
        ("repo://search{?q,page}", "repo://search?q=a%26b&page=2"),
        ("repo://search{?q,page}", "repo://search"),
        ("repo://search{?q}", "repo://search?q="),
        ("repo://search{?tags*}", "repo://search?tags=a&tags=b"),
        ("repo://search{?options*}", "repo://search?sort=date&limit=2"),
        ("repo://search?q=one{&page}", "repo://search?q=one&page=2"),
        ("repo://file{;mode,empty}", "repo://file;mode=text;empty"),
        ("repo://file{.ext}", "repo://file.md"),
        ("repo://file{#section}", "repo://file#overview"),
        ("repo://{x,y}", "repo://one,two"),
        ("repo://{name:2}", "repo://%E4%B8%AD%E6%96%87"),
        ("repo://{name:2}/{name}", "repo://ab/abcd"),
        ("repo://café/{name}", "repo://caf%C3%A9/file"),
        ("repo://{x:1}{y}", "repo://ab"),
        ("repo://{x}{x}", "repo://aa"),
        ("repo://{+x}/{+x}", "repo://a/b/a/b"),
        ("repo://{x*}/{x}", "repo://a,b/a,b"),
        ("repo://{x}{?x}", "repo://?x="),
        ("repo://literal%2f/{x}/{x}", "repo://literal%2F/a%2fb/a%2Fb"),
        ("repo://search{?path%2f}", "repo://search?path%2F=a"),
        # As servers list them: several variables, escapes in either letter case, an empty value.
        ("repo://{owner}/{repo}/contents{/path*}", "repo://octo/hello/contents/src/a%20b.py"),
        ("repo://{owner}/{repo}/contents{/path*}", "repo://octo/hello/contents"),
        (
            "repo://{owner}/{repo}/refs/heads/{branch}/contents{/path*}",
            "repo://octo/hello/refs/heads/fix%2fone/contents/README.md",
        ),
        ("file:///{path}", "file:///home%2Fcaf%c3%a9.txt"),
        ("notes://caf%c3%a9/{id}/{part}{?format}", "notes://caf%C3%A9/7/?format=md"),
        ("notes://café/{id}{?format,page}", "notes://caf%c3%a9/7?format="),
    ],
)
def test_resource_template_expansions(template, uri):
    assert matches_resource_template(template, uri)


@pytest.mark.parametrize(
    "template,uri",
    [
        ("repo://files/{path}", "repo://files/a/b"),
        ("repo://files/{path}", "repo://files/a?secret=1"),
        ("repo://files/{path}", "repo://other/a"),
        ("repo://files/{path}", "repo://files/a%ZZ"),
        ("repo://files/{path}", "repo://files/a b"),
        ("repo://search{?q}", "repo://search?admin=1"),
        ("repo://search{?q}", "repo://search?q=x&admin=1"),
        ("repo://{name:2}", "repo://abc"),
        ("repo://{name}/{name}", "repo://a/b"),
        ("repo://{name:2}/{name}", "repo://xy/abcd"),
        ("repo://{name:2}/{name:3}/{name:4}", "repo://ab/abc/abXY"),
        ("repo://{path}", "repo://\ud800"),
        ("repo://{broken", "repo://x"),
        ("repo://{name..field}", "repo://x"),
        ("repo://{path:0}", "repo://x"),
        ("repo://{}", "repo://x"),
        ("repo://{path}{", "repo://x"),
        ("repo://{x}/{x*}", "repo://a/b"),
        ("repo://{x*}/{x}", "repo://a/b"),
        ("repo://{x}{?x}", "repo://a"),
        ("repo://{x}{?x}", "repo://?x=a"),
        ("repo://{x*}{?x}", "repo://a,b?x=a"),
        ("repo://search{?options*}", "repo://search?sort=1&sort=2"),
    ],
)
def test_resource_templates_do_not_widen_literal_or_encoding_boundaries(template, uri):
    assert not matches_resource_template(template, uri)


@pytest.mark.timeout(2)
def test_adversarial_templates_and_uris_are_bounded():
    template = "repo:" + "{/items*}" * 30 + "/end"
    assert not matches_resource_template(template, "repo:" + "/a,b,c" * 500 + "/no")
    assert not matches_resource_template("x" * 3000, "x")
    assert not matches_resource_template("repo://{+path}", "repo://" + "x" * 9000)


@pytest.mark.parametrize(
    ("value", "operator"),
    [
        *(({"key": "a=b,c=d"}, operator) for operator in ["", "+", "#", ".", "/", ";", "?", "&"]),
        # One operator of each way to join and escape.
        *(
            (value, operator)
            for value in ["a/b", "中", ["a,b", "c"]]
            for operator in ["", "+", ".", "?"]
        ),
    ],
)
def test_repeated_variables_recreate_the_same_scalar_list_or_map(value, operator):
    template = "repo:" + "{" + operator + "x*}" + "/again/{x}"
    uri = URITemplate(template).expand({"x": value})
    assert matches_resource_template(template, uri)


@pytest.mark.timeout(2)
def test_ambiguous_search_exhaustion_is_distinct_from_a_non_match(monkeypatch):
    from cloud_agent.mcp import resource_template_values

    monkeypatch.setattr(resource_template_values, "MAX_MATCH_STEPS", 100)
    with pytest.raises(TemplateMatchLimit):
        matches_resource_template("repo://{a}{b}{c}{a}{b}{c}", "repo://different")


@pytest.mark.timeout(2)
@pytest.mark.parametrize(
    "template,uri",
    [
        ("repo://{+x}{+y}/{x}", "repo://" + "a" * 4000 + "/different"),
        ("repo://{+x*}/again/{x}", "repo://" + "=" * 4000 + "/again/x"),
        ("repo://{x}-{x}", "repo://" + "a-" * 1000 + "b"),
    ],
)
def test_production_budget_stops_a_long_lexically_valid_ambiguous_uri(template, uri):
    with pytest.raises(TemplateMatchLimit):
        matches_resource_template(template, uri)


def test_scoped_uris_preserve_percent_encoding_and_template_syntax():
    original = "repo://files/{+path}?literal=%252F#section"
    assert split_resource_uri(resource_uri(7, original)) == ("7", original)


def test_result_scoping_keeps_arbitrary_tool_data_unchanged():
    result = {
        "content": [
            {"type": "resource", "resource": {"uri": "repo://file", "text": "body"}},
            {"type": "resource_link", "uri": "repo://file", "name": "File"},
            {"type": "text", "text": "repo://file"},
        ],
        "structuredContent": {"uri": "repo://file"},
    }
    scoped = scope_resource_result(result, 7)
    assert scoped["content"][0]["resource"]["uri"] == "mcp-resource://7/repo://file"
    assert scoped["content"][1]["uri"] == "mcp-resource://7/repo://file"
    assert scoped["content"][2] == result["content"][2]
    assert scoped["structuredContent"] == result["structuredContent"]
    assert result["content"][0]["resource"]["uri"] == "repo://file"


@pytest.mark.parametrize(
    "template",
    [
        pytest.param("repo://" + "a" * 2000 + "/{x}/end", id="another-ending"),
        pytest.param("repo://{x}" + "/{x}" * 30 + "/b/{x}", id="another-middle"),
        pytest.param("repo://" + "{x}" * 600, id="too-many-expressions"),
    ],
)
def test_templates_ruled_out_by_their_literals_still_spend_the_limit(template):
    """A listing may hold 2,000 of them, and each one's text and the address are read."""
    budget = MatchBudget()
    uri = "repo://" + "a" * 2000 + "/" * 6000
    with pytest.raises(TemplateMatchLimit):
        for _ in range(resource_template_values.MAX_MATCH_STEPS // (len(uri) // 64)):
            assert not resource_templates.matches_resource_template(template, uri, budget)


@pytest.mark.parametrize(
    ("template", "uri", "matches"),
    [
        # A literal may stand more than once, or in a value as well.
        ("a://{x}/b/{y}", "a://b/b/b/b", False),
        ("a://{+x}/b/{y}", "a://b/b/b/b", True),
        ("a://{x}/aba", "a://q/aba", True),
        # The first and the last literal may not share characters.
        ("a://b{x}b", "a://b", False),
        ("a://b{x}b", "a://bb", True),
        ("a://{x}ab{y}ba", "a://aba", False),
        # Encoded as in the address, in either letter case.
        ("a://{x}/caf\u00e9/{y}", "a://1/caf%c3%A9/2", True),
        ("a://{x}/50%2f/{y}", "a://1/50%2F/2", True),
        ("a://{x}/caf\udce9/{y}", "a://1/caf/2", False),
    ],
)
def test_the_literals_of_a_template_rule_out_only_mismatches(template, uri, matches):
    assert matches_resource_template(template, uri) is matches
