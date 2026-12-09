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
    check_review,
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
        ("PUT", "/repos/owner/repo/pulls/7/update-branch"),
        ("POST", "/repos/owner/repo/pulls/7/reviews"),
        ("POST", "/repos/owner/repo/pulls/7/reviews/9/events"),
        ("PUT", "/repos/owner/repo/pulls/7/reviews/9"),
        ("POST", "/repos/owner/repo/issues/7/comments"),
        ("POST", "/repos/owner/repo/pulls/7/comments/9/replies"),
        ("POST", "/repos/owner/repo/actions/runs/5/rerun-failed-jobs"),
        ("PATCH", "/repos/owner/repo/git/refs/heads/feature/x"),
        ("GET", "/user"),
        ("GET", "/rate_limit"),
    ],
)
def test_the_work_of_a_pull_request_speaks_as_the_owner(method, path):
    assert _api(method, path).outcome is Outcome.CREDENTIAL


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
    ("host", "method", "path"),
    [
        # A server on the way may end the path, or a segment, at each of these.
        (API_HOST, "GET", "/repos/owner/repo/hooks#x"),
        (API_HOST, "GET", "/repos/owner/repo/actions/secrets#"),
        (API_HOST, "GET", "/repos/owner/repo/hooks?x"),
        (API_HOST, "GET", "/repos/owner/repo/hooks;x"),
        (API_HOST, "GET", "/repos/owner/repo/hooks\x00"),
        (API_HOST, "GET", "/repos/owner/repo/hooks\x7f"),
        # ``$`` matches before a final newline: these matched the allowlist and
        # the Git address, but not the exact paths whose body is checked.
        (API_HOST, "POST", "/repos/owner/repo/git/refs\n"),
        (API_HOST, "POST", "/repos/owner/repo/pulls/7/reviews\n"),
        (WEB_HOST, "POST", "/owner/repo.git/git-receive-pack\n"),
        # Wherever the path points.
        (API_HOST, "GET", "/user#"),
        (API_HOST, "GET", "/repos/other/repo/pulls#x"),
    ],
)
def test_a_path_a_server_could_end_early_is_refused(host, method, path):
    """The decision reads the decoded path, where each of these is part of a name."""
    decision = decide(host=host, method=method, path=path, query="", session_repo=_REPO)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "a path that holds #, ?, ; or a control character is not relayed"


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


def test_a_review_is_read_before_it_is_sent():
    for path in ("/repos/owner/repo/pulls/7/reviews", "/repos/owner/repo/pulls/7/reviews/9/events"):
        decision = _api("POST", path)
        assert decision.outcome is Outcome.CREDENTIAL
        assert decision.inspect_review and decision.inspect_json
    # Rewording a review, or deleting a pending one, cannot approve anything.
    for method in ("PUT", "DELETE"):
        decision = _api(method, "/repos/owner/repo/pulls/7/reviews/9")
        assert decision.outcome is Outcome.CREDENTIAL
        assert not decision.inspect_review


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PUT", "/repos/owner/repo/pulls/7/reviews/9/dismissals"),
        ("POST", "/repos/owner/repo/pulls/7/reviews/9/dismissals"),
        # GitHub submits a pending review with POST alone.
        ("PUT", "/repos/owner/repo/pulls/7/reviews/9/events"),
    ],
)
def test_a_review_is_never_dismissed_as_the_owner(method, path):
    """A person's review, changes they requested included, is not the session's to take away."""
    assert _api(method, path).outcome is Outcome.REFUSE


@pytest.mark.parametrize(
    "review",
    [
        {},
        {"body": "pending"},
        {"event": None, "body": "pending"},
        {"event": "COMMENT", "body": "x"},
        {"event": "REQUEST_CHANGES", "body": "x"},
        {"event": "comment"},
        {"event": "Request_Changes"},
        {"Event": "COMMENT"},
    ],
)
def test_a_review_may_comment_request_changes_or_stay_pending(review):
    check_review(review)


@pytest.mark.parametrize(
    "review",
    [
        {"event": "APPROVE"},
        {"event": "approve"},
        {"event": "Approve"},
        # No other word either, so no spelling GitHub might read as an approval.
        {"event": " APPROVE"},
        {"event": "APPROVED"},
        {"event": ""},
        {"event": ["APPROVE"]},
        {"event": True},
        # The key in another letter case is read as the event as well.
        {"Event": "APPROVE"},
        {"EVENT": "approve"},
        {"event": "COMMENT", "Event": "APPROVE"},
        ["APPROVE"],
        "APPROVE",
        None,
    ],
)
def test_a_review_never_approves(review):
    with pytest.raises(PushRefused):
        check_review(review)


@pytest.mark.parametrize(
    "path",
    [
        "/repos/owner/repo/pulls",
        "/repos/owner/repo/git/refs",
        "/repos/owner/repo/pulls/7/reviews",
        "/repos/owner/repo/pulls/7/reviews/9/events",
    ],
)
def test_a_body_the_relay_checks_comes_with_no_query_string(path):
    """GitHub may read a parameter from the query string as from the body."""
    assert _api("POST", path).outcome is Outcome.CREDENTIAL
    decision = _api("POST", path, query="event=APPROVE")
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
