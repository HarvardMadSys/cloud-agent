"""What the GitHub relay lets a conversation do as its owner, rule by rule."""

from __future__ import annotations

import pytest

from cloud_agent.source_control.github_relay_policy import (
    API_HOST,
    WEB_HOST,
    Outcome,
    PushRefused,
    RefUpdate,
    check_push_commands,
    check_ref_creation,
    decide,
    split_push_commands,
)
from cloud_agent.tokens import (
    InvalidAgentToken,
    mint_residency_github_token,
    mint_residency_mcp_token,
    parse_residency_github_token,
    parse_residency_mcp_token,
)
from cloud_agent_shared.shared_protocol import (
    is_residency_github_credential,
    is_residency_mcp_credential,
)

_REPO = "Owner/Repo"
_OID = "a" * 40
_ZERO = "0" * 40


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "relay-policy-test-secret")


def _api(method: str, path: str, repo: str | None = _REPO, query: str = ""):
    return decide(host=API_HOST, method=method, path=path, query=query, session_repo=repo)


def _web(method: str, path: str, query: str = "", repo: str | None = _REPO):
    return decide(host=WEB_HOST, method=method, path=path, query=query, session_repo=repo)


def test_the_placeholder_names_its_residency_and_is_no_mcp_credential():
    token = mint_residency_github_token(thread_id="athr_1", residency_generation=3)
    assert is_residency_github_credential(token)
    assert not is_residency_mcp_credential(token)
    assert parse_residency_github_token(token) == {"thread_id": "athr_1", "residency_generation": 3}
    with pytest.raises(InvalidAgentToken):
        parse_residency_mcp_token(token)
    with pytest.raises(InvalidAgentToken):
        parse_residency_github_token(
            mint_residency_mcp_token(thread_id="athr_1", residency_generation=3)
        )
    forged = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(InvalidAgentToken):
        parse_residency_github_token(forged)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/repos/owner/repo"),
        ("GET", "/repos/owner/repo/pulls/7"),
        ("GET", "/repos/owner/repo/commits/" + _OID + "/check-runs"),
        ("POST", "/repos/owner/repo/pulls"),
        ("PATCH", "/repos/owner/repo/pulls/7"),
        ("PUT", "/repos/owner/repo/pulls/7/merge"),
        ("POST", "/repos/owner/repo/issues/7/comments"),
        ("POST", "/repos/owner/repo/pulls/7/comments/9/replies"),
        ("POST", "/repos/owner/repo/actions/runs/5/rerun-failed-jobs"),
        ("POST", "/repos/owner/repo/actions/runs/5/rerun"),
        ("POST", "/repos/owner/repo/actions/runs/5/cancel"),
        ("POST", "/repos/owner/repo/actions/jobs/9/rerun"),
        ("PATCH", "/repos/owner/repo/git/refs/heads/feature/x"),
        ("GET", "/user"),
        ("GET", "/rate_limit"),
    ],
)
def test_the_work_of_a_pull_request_speaks_as_the_owner(method, path):
    assert _api(method, path).outcome is Outcome.CREDENTIAL


@pytest.mark.parametrize("workflow", ["deploy.yml", "release.yaml", "1234"])
def test_dispatching_a_workflow_is_refused(workflow):
    """A dispatch starts a deploy or a release on any ref, with that workflow's secrets.

    A rerun or a cancel acts on a run that already exists, with the workflow
    file it already used, and stays allowed (above).
    """
    rest = f"/actions/workflows/{workflow}/dispatches"
    decision = _api("POST", "/repos/owner/repo" + rest)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == f"POST {rest} is not something this session may do to its repository"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PATCH", "/repos/owner/repo"),
        ("DELETE", "/repos/owner/repo"),
        ("POST", "/repos/owner/repo/hooks"),
        ("GET", "/repos/owner/repo/hooks"),
        ("GET", "/repos/owner/repo/actions/secrets"),
        ("PUT", "/repos/owner/repo/actions/secrets/TOKEN"),
        ("GET", "/repos/owner/repo/environments/prod/secrets"),
        ("PUT", "/repos/owner/repo/branches/dev/protection"),
        ("PUT", "/repos/owner/repo/collaborators/someone"),
        ("POST", "/repos/owner/repo/transfer"),
        ("DELETE", "/repos/owner/repo/git/refs/heads/dev"),
        ("POST", "/repos/owner/repo/keys"),
    ],
)
def test_a_repository_s_administration_and_secrets_are_refused(method, path):
    assert _api(method, path).outcome is Outcome.REFUSE


@pytest.mark.parametrize(
    "path",
    [
        # A name GitHub receives as one escaped segment arrives decoded, as several.
        "/repos/owner/repo/environments/prod/eu/variables",
        "/repos/owner/repo/environments/prod/eu/secrets/TOKEN",
        "/repos/owner/repo/branches/release/1.x/protection",
        "/repos/owner/repo/branches/release/1.x/protection/required_status_checks",
        "/repos/owner/repo/collaborators/a/b/permission",
        # GitHub's router collapses an empty segment and may accept a format.
        "/repos/owner/repo//hooks",
        "/repos/owner/repo//actions/secrets",
        "/repos/owner/repo/pulls//7",
        "/repos/owner/repo/hooks.json",
        "/repos/owner/repo/branches/dev/protection.json",
        "/repos/owner/repo/HOOKS",
        # Secrets and administration the first list did not name.
        "/repos/owner/repo/actions/organization-secrets",
        "/repos/owner/repo/actions/organization-variables",
        "/repos/owner/repo/secret-scanning/alerts",
        "/repos/owner/repo/secret-scanning/alerts/3/locations",
        "/repos/owner/repo/environments",
        "/repos/owner/repo/environments/prod/deployment-branch-policies",
        # Unpublished vulnerability data.
        "/repos/owner/repo/security-advisories",
        "/repos/owner/repo/security-advisories/GHSA-xxxx-xxxx-xxxx",
        "/repos/owner/repo/code-scanning/alerts",
        "/repos/owner/repo/code-scanning/analyses/4",
        "/repos/owner/repo/dependabot/alerts",
        "/repos/owner/repo/dependabot/alerts/2",
        "/repos/owner/repo/vulnerability-alerts",
    ],
)
def test_a_read_that_reaches_administration_by_another_spelling_is_refused(path):
    assert _api("GET", path).outcome is Outcome.REFUSE


@pytest.mark.parametrize(
    "path",
    [
        "/repos/owner/repo/branches/feature/x",
        "/repos/owner/repo/branches/feat/protection-docs",
        "/repos/owner/repo/contents/package.json",
        "/repos/owner/repo/contents/docs/hooks.md",
        "/repos/owner/repo/deployments",
        "/repos/owner/repo/actions/runs/5/jobs",
        "/repos/owner/repo/",
        "/repos/owner/repo/compare/main...feature/x",
        "/repos/owner/repo/compare/" + _OID + "..." + "b" * 40,
    ],
)
def test_a_read_that_only_resembles_a_denied_one_still_speaks_as_the_owner(path):
    assert _api("GET", path).outcome is Outcome.CREDENTIAL


@pytest.mark.parametrize(
    "path",
    [
        "/repos/owner/repo/compare/main...someone:private-fork:secret",
        "/repos/owner/repo/compare/main...someone:feature",
        "/repos/owner/repo/compare/someone:main...feature",
        "/repos/owner/repo/compare/main...someone:feature/x",
        "/repos/owner/repo/COMPARE/main...someone:feature",
        "/repos/owner/repo/compare.json/main...someone:feature",
        # As a router that trims a segment or drops its ``;`` parameters reads it.
        "/repos/owner/repo/compare;x/main...someone:feature",
        "/repos/owner/repo/compare /main...someone:feature",
    ],
)
def test_a_comparison_with_another_repository_in_the_network_is_refused(path):
    """``user:ref`` names a branch of a fork, which the owner's token may read.

    A ref name cannot hold ``:``, so no comparison within the repository is lost.
    """
    decision = _api("GET", path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "comparing with another repository is not relayed"


@pytest.mark.parametrize(
    "path",
    [
        "/repos/owner/repo/security-advisories",
        "/repos/owner/repo/security-advisories/GHSA-xxxx-xxxx-xxxx",
        "/repos/owner/repo/code-scanning/alerts",
        "/repos/owner/repo/CODE-SCANNING/analyses/4",
        "/repos/owner/repo/dependabot/alerts",
        "/repos/owner/repo/dependabot/alerts/2",
        "/repos/owner/repo/vulnerability-alerts",
    ],
)
def test_a_security_alert_or_advisory_is_refused_as_one(path):
    """Not as administration or secrets, which would send the agent looking elsewhere."""
    decision = _api("GET", path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "a repository's security alerts and advisories are not relayed"


@pytest.mark.parametrize(
    "path",
    [
        "/repos/owner/repo/hooks",
        "/repos/owner/repo/dependabot/secrets",
        "/repos/owner/repo/dependabot/secrets/TOKEN",
        "/repos/owner/repo/secret-scanning/alerts",
        "/repos/owner/repo/environments/prod/secrets",
    ],
)
def test_a_read_of_administration_or_secrets_is_refused_as_one(path):
    decision = _api("GET", path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "a repository's administration and secrets are not relayed"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        # Read with ``\`` as ``/`` and dot segments resolved, these are
        # ``GET hooks``, a branch deletion, a tag update and another
        # repository's pull requests.
        ("GET", "/repos/owner/repo/x\\..\\hooks"),
        ("DELETE", "/repos/owner/repo/issues/1/labels/x\\..\\..\\..\\..\\git\\refs\\heads\\main"),
        ("PATCH", "/repos/owner/repo/git/refs/heads/x\\..\\..\\tags\\v1"),
        ("GET", "/repos/owner/repo/..\\..\\other/repo/pulls"),
    ],
)
def test_a_backslash_in_a_path_is_refused(method, path):
    """Every rule here splits a path on ``/`` only; a server may split on ``\\`` too."""
    decision = _api(method, path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "a backslash in a path is not relayed"


@pytest.mark.parametrize(
    "path",
    [
        # Whitespace or ``;`` parameters beside a denied word, as a router that
        # trims a segment, or drops its parameters, would read them.
        "/repos/owner/repo/hooks ",
        "/repos/owner/repo/ hooks",
        "/repos/owner/repo/hooks;x",
        "/repos/owner/repo/hooks;/1",
        "/repos/owner/repo/hooks.json ",
        "/repos/owner/repo/actions/secrets\u00a0",
        "/repos/owner/repo/actions;x/secrets",
        "/repos/owner/repo/branches/main/protection ",
        "/repos/owner/repo/branches/main/protection;x/required_status_checks",
        "/repos/owner/repo/dependabot /alerts",
    ],
)
def test_a_denied_read_with_whitespace_or_parameters_beside_its_word_is_refused(path):
    decision = _api("GET", path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason.endswith("are not relayed")


@pytest.mark.parametrize(
    "path",
    [
        "/repos/owner/repo/ /hooks",
        "/repos/owner/repo/pulls/;x/7",
        "/repos/owner/repo/actions/ /secrets",
    ],
)
def test_a_segment_only_a_lenient_router_would_drop_is_an_empty_one(path):
    decision = _api("GET", path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "an empty path segment is not relayed"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/repos/owner/repo/hoo\x00ks"),
        ("GET", "/repos/owner/repo/hooks\t"),
        ("GET", "/repos/owner/repo/hooks\x85"),
        ("GET", "/repos/owner/repo/contents/a\nb"),
        # The rules' ``$`` matches before a final line feed.
        ("GET", "/repos/owner/repo/pulls\n"),
        ("PATCH", "/repos/owner/repo/git/refs/heads/a\x7fb"),
    ],
)
def test_a_control_character_in_a_path_is_refused(method, path):
    """No name GitHub routes by holds one, and a server that drops one reads another name."""
    decision = _api(method, path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "a control character in a path is not relayed"


def test_a_control_character_in_a_git_path_is_refused():
    decision = _web("GET", "/owner/repo.git/info/refs\n", query="service=git-upload-pack")
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "a control character in a path is not relayed"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        # A label, a file and a branch may hold a space or a ``;``.
        ("DELETE", "/repos/owner/repo/issues/1/labels/good first issue"),
        ("POST", "/repos/owner/repo/issues/1/labels"),
        ("GET", "/repos/owner/repo/labels/good first issue"),
        ("GET", "/repos/owner/repo/contents/docs/My Notes; draft.md"),
        ("GET", "/repos/owner/repo/branches/fix;semicolon"),
        ("PATCH", "/repos/owner/repo/git/refs/heads/fix;semicolon"),
        ("GET", "/repos/owner/repo/contents/hooks /x.md"),
    ],
)
def test_whitespace_and_parameters_elsewhere_still_speak_as_the_owner(method, path):
    assert _api(method, path).outcome is Outcome.CREDENTIAL


#: One write of each shape the allowlist holds, after ``/repos/owner/repo``.
_ALLOWED_WRITES = (
    ("POST", "/pulls"),
    ("PATCH", "/pulls/1"),
    ("PUT", "/pulls/1/merge"),
    ("PUT", "/pulls/1/update-branch"),
    ("POST", "/pulls/1/requested_reviewers"),
    ("POST", "/pulls/1/reviews"),
    ("PUT", "/pulls/1/reviews/2"),
    ("POST", "/pulls/1/reviews/2/events"),
    ("PUT", "/pulls/1/reviews/2/dismissals"),
    ("POST", "/pulls/1/comments/2/replies"),
    ("PATCH", "/pulls/comments/1"),
    ("POST", "/issues"),
    ("PATCH", "/issues/1"),
    ("POST", "/issues/1/comments"),
    ("DELETE", "/issues/comments/1"),
    ("POST", "/issues/1/labels"),
    ("DELETE", "/issues/1/labels/bug"),
    ("POST", "/issues/1/assignees"),
    ("POST", "/pulls/comments/1/reactions"),
    ("POST", "/statuses/" + "a" * 40),
    ("POST", "/check-runs"),
    ("PATCH", "/check-runs/1"),
    ("POST", "/check-suites/1/rerequest"),
    ("POST", "/actions/runs/1/rerun-failed-jobs"),
    ("POST", "/actions/jobs/1/rerun"),
    ("POST", "/git/refs"),
    ("PATCH", "/git/refs/heads/main"),
    ("POST", "/merges"),
)
#: Where a segment may hold whitespace or a ``;``: a label's name, a branch's.
_FREE_SEGMENTS = {("DELETE", "/issues/1/labels/bug"), ("PATCH", "/git/refs/heads/main")}


def _lenient_variants(rest: str) -> list[tuple[str, str]]:
    """``rest`` with whitespace or a ``;`` parameter beside each segment, and what is left.

    What is left is the segment a router that trims a segment and drops its
    ``;`` parameters would read.
    """
    variants = []
    segments = rest.split("/")
    for index in range(1, len(segments)):
        for form in ("{};x", "{};", "{} ", " {}", "{}\u00a0"):
            changed = list(segments)
            changed[index] = form.format(segments[index])
            variants.append(("/".join(changed), segments[index]))
    return variants


@pytest.mark.parametrize(("method", "rest"), _ALLOWED_WRITES)
def test_a_write_with_whitespace_or_parameters_beside_a_segment_is_refused_or_harmless(
    method, rest
):
    """Allowlisted writes are matched as sent, so a variant matches only where a name may vary.

    A router that trims a segment and drops its ``;`` parameters reads such a
    variant as another label or branch in the same place: the same write.
    """
    assert _api(method, "/repos/owner/repo" + rest).outcome is Outcome.CREDENTIAL
    for variant, segment in _lenient_variants(rest):
        decision = _api(method, "/repos/owner/repo" + variant)
        if (method, rest) in _FREE_SEGMENTS and segment == rest.rsplit("/", 1)[-1]:
            assert decision.outcome is Outcome.CREDENTIAL, variant
        else:
            assert decision.outcome is Outcome.REFUSE, variant


@pytest.mark.parametrize(
    ("method", "path"),
    [
        # Read leniently, a tag update, an issue, another label's path, a
        # denied read and another repository.
        ("PATCH", "/repos/owner/repo/git/refs/heads/..;x/tags/v1"),
        ("PATCH", "/repos/owner/repo/git/refs/heads/main/.. /.. /tags/v1"),
        ("PATCH", "/repos/owner/repo/git/refs/heads/.;/main"),
        ("DELETE", "/repos/owner/repo/issues/1/labels/..;x"),
        ("GET", "/repos/owner/repo/pulls/..;/hooks"),
        ("GET", "/repos/owner/repo/..;/..;/other/repo/pulls"),
    ],
)
def test_a_segment_only_a_lenient_router_would_read_as_a_dot_segment_is_one(method, path):
    decision = _api(method, path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "a dot segment is not relayed"


def test_graphql_is_refused_with_the_rest_alternative():
    decision = _api("POST", "/graphql")
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason.startswith("GitHub GraphQL is not available from Cloud Agent sessions:")
    assert "gh api repos/" in decision.reason


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/repos/other/repo/pulls"),
        ("POST", "/repos/other/repo/pulls"),
        ("GET", "/search/code"),
        ("GET", "/users/someone"),
        ("GET", "/repositories/123"),
    ],
)
def test_anything_else_goes_as_nobody(method, path):
    assert _api(method, path).outcome is Outcome.ANONYMOUS


def test_a_conversation_without_a_repository_never_speaks_as_anyone():
    assert _api("GET", "/repos/owner/repo/pulls", repo=None).outcome is Outcome.ANONYMOUS
    assert _web(
        "GET", "/owner/repo.git/info/refs", "service=git-upload-pack", repo=None
    ).outcome is (Outcome.ANONYMOUS)


def test_git_smart_http_for_the_conversation_s_repository():
    fetch = _web("GET", "/owner/repo.git/info/refs", "service=git-upload-pack")
    advertise = _web("GET", "/OWNER/REPO/info/refs", "service=git-receive-pack")
    upload = _web("POST", "/owner/repo.git/git-upload-pack")
    push = _web("POST", "/owner/repo.git/git-receive-pack")
    assert {fetch.outcome, advertise.outcome, upload.outcome, push.outcome} == {Outcome.CREDENTIAL}
    assert push.inspect_push and not upload.inspect_push
    assert _web("GET", "/owner/repo.git/info/refs", "service=other").outcome is Outcome.REFUSE
    assert _web("GET", "/owner/repo/pulls").outcome is Outcome.ANONYMOUS
    assert _web("POST", "/other/repo.git/git-receive-pack").outcome is Outcome.ANONYMOUS


def test_creating_a_pull_request_is_recorded_and_creating_a_ref_is_inspected():
    assert _api("POST", "/repos/owner/repo/pulls").records_pull_request
    assert not _api("PATCH", "/repos/owner/repo/pulls/7").records_pull_request
    assert _api("POST", "/repos/owner/repo/git/refs").inspect_ref_creation
    check_ref_creation("refs/heads/feature")
    for ref in ("refs/tags/v1", "refs/heads/", "refs/notes/x", None):
        with pytest.raises(PushRefused):
            check_ref_creation(ref)


@pytest.mark.parametrize(
    "path",
    [
        "/repos/owner/repo/pulls",
        "/repos/owner/repo/git/refs",
    ],
)
def test_a_body_the_relay_checks_comes_with_no_query_string(path):
    """GitHub may read a parameter from the query string as from the body."""
    assert _api("POST", path).outcome is Outcome.CREDENTIAL
    decision = _api("POST", path, query="ref=refs/tags/v1")
    assert decision.outcome is Outcome.REFUSE
    assert (
        decision.reason
        == f"a query string is not relayed with POST {path[len('/repos/owner/repo') :]}"
    )


def test_a_query_string_stays_where_no_body_is_checked():
    for method, path in (
        ("GET", "/repos/owner/repo/pulls"),
        ("POST", "/repos/owner/repo/issues/7/comments"),
        ("PUT", "/repos/owner/repo/pulls/7/merge"),
    ):
        assert _api(method, path, query="state=open").outcome is Outcome.CREDENTIAL


def _pkt(text: str) -> bytes:
    return f"{len(text) + 4:04x}".encode() + text.encode()


def test_push_commands_are_read_through_the_flush_packet():
    body = (
        _pkt(f"{_ZERO} {_OID} refs/heads/feature\0report-status side-band-64k\n")
        + _pkt(f"{_OID} {'b' * 40} refs/heads/other\n")
        + b"0000PACK..."
    )
    updates, consumed = split_push_commands(body)
    assert updates == [
        RefUpdate(_ZERO, _OID, "refs/heads/feature"),
        RefUpdate(_OID, "b" * 40, "refs/heads/other"),
    ]
    assert body[consumed:] == b"PACK..."
    assert split_push_commands(body[:10]) is None
    with pytest.raises(PushRefused):
        split_push_commands(b"zzzz")


def test_a_push_may_write_branches_only_and_delete_nothing():
    check_push_commands(
        [RefUpdate(_ZERO, _OID, "refs/heads/new"), RefUpdate(_OID, "c" * 40, "refs/heads/old")]
    )
    for update in (
        RefUpdate(_OID, _ZERO, "refs/heads/dev"),
        RefUpdate(_ZERO, _OID, "refs/tags/v1"),
        RefUpdate(_ZERO, _OID, "refs/pull/1/head"),
    ):
        with pytest.raises(PushRefused):
            check_push_commands([update])
    with pytest.raises(PushRefused):
        check_push_commands([])
