"""What the GitHub relay lets a conversation do as its owner, rule by rule."""

from __future__ import annotations

import json

import pytest

from cloud_agent.source_control.github_relay_policy import (
    API_HOST,
    WEB_HOST,
    AnswerWithheld,
    Outcome,
    PushRefused,
    RefsRefused,
    RefUpdate,
    check_lfs_request,
    check_pull_request_head,
    check_push_commands,
    check_ref_creation,
    decide,
    is_lfs_request,
    lfs_download_answer,
    links_by_name,
    push_refusal_answer,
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
        ("GET", "/repos/owner/repo/commits/" + _OID + "/check-runs"),
        ("POST", "/repos/owner/repo/actions/runs/5/cancel"),
        ("PATCH", "/repos/owner/repo/git/refs/heads/feature/x"),
        ("GET", "/user"),
    ],
)
def test_the_work_of_a_pull_request_speaks_as_the_owner(method, path):
    """With one write of each other allowed shape in ``_ALLOWED_WRITES``."""
    assert _api(method, path).outcome is Outcome.CREDENTIAL


@pytest.mark.parametrize("workflow", ["deploy.yml", "1234"])
def test_dispatching_a_workflow_is_refused(workflow):
    """A dispatch starts a deploy or a release on any ref, with that workflow's secrets."""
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
        ("GET", "/repos/owner/repo/actions/secrets"),
        ("PUT", "/repos/owner/repo/actions/secrets/TOKEN"),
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
        "/repos/owner/repo/secret-scanning/alerts/3/locations",
        "/repos/owner/repo/environments",
        "/repos/owner/repo/environments/prod/deployment-branch-policies",
        # Unpublished vulnerability data is refused as one, below.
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
        "/repos/owner/repo/actions/caches",
        "/repos/owner/repo/actions/cache/usage",
        "/repos/owner/repo/collaborators",
        "/repos/owner/repo/topics",
        "/repos/owner/repo/tags",
        "/repos/owner/repo/pages",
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
    """``user:ref`` names a branch of a fork, which the owner's token may read."""
    decision = _api("GET", path)
    assert decision.outcome is Outcome.REFUSE
    assert decision.reason == "comparing with another repository is not relayed"


@pytest.mark.parametrize(
    "path",
    [
        "/repos/owner/repo/security-advisories",
        "/repos/owner/repo/code-scanning/alerts",
        "/repos/owner/repo/CODE-SCANNING/analyses/4",
        "/repos/owner/repo/dependabot/alerts",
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
        "/repos/owner/repo/traffic/clones",
        "/repos/owner/repo/traffic/popular/paths",
        "/repos/owner/repo/teams",
        "/repos/owner/repo/interaction-limits",
        "/repos/owner/repo/interaction-limits/pulls/bypass-list",
        "/repos/owner/repo/automated-security-fixes",
        "/repos/owner/repo/code-security-configuration",
        "/repos/owner/repo/immutable-releases",
        "/repos/owner/repo/tags/protection",
        "/repos/owner/repo/actions/cache/retention-limit",
        "/repos/owner/repo/actions/policies",
        "/repos/owner/repo/actions/policies/7",
        "/repos/owner/repo/copilot/code-review/settings",
        "/repos/owner/repo/code-quality/setup",
        "/repos/owner/repo/pages/health",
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
    """Allowlisted writes are matched as sent, so a variant matches only where a name may vary."""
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
        RefUpdate(_OID, "refs/heads/feature"),
        RefUpdate("b" * 40, "refs/heads/other"),
    ]
    assert body[consumed:] == b"PACK..."
    assert split_push_commands(body[:10]) is None
    with pytest.raises(PushRefused):
        split_push_commands(b"zzzz")


def _shallow_push(ref: str, new: str = _OID) -> bytes:
    """A push from a checkout without its history, as a sandbox's is."""
    return (
        _pkt(f"shallow {'c' * 40}")
        + _pkt(f"shallow {'d' * 40}\n")
        + _pkt(f"{_ZERO} {new} {ref}\0 report-status-v2 side-band-64k object-format=sha1")
        + b"0000PACK"
    )


def test_a_push_from_a_shallow_checkout_is_read_and_refused_like_any_other():
    head = _shallow_push("refs/heads/fix")
    split = split_push_commands(head)
    assert split is not None and split[0] == [RefUpdate(_OID, "refs/heads/fix")]
    assert head[split[1] :] == b"PACK"
    check_push_commands(split[0])
    for ref, new in (("refs/tags/v1", _OID), ("refs/heads/old", _ZERO)):
        head = _shallow_push(ref, new)
        split = split_push_commands(head)
        assert split is not None and split[0] == [RefUpdate(new, ref)]
        with pytest.raises(RefsRefused) as refusal:
            check_push_commands(split[0])
        [band] = _packets(push_refusal_answer(head, str(refusal.value)))
        assert band[:1] == b"\x01"
        assert _packets(band[1:]) == [b"unpack ok\n", f"ng {ref} {refusal.value}\n".encode()]


def test_a_signed_push_is_refused_with_a_reason_git_shows():
    head = (
        _pkt(f"shallow {'c' * 40}")
        + _pkt("push-cert\0 report-status side-band-64k\n")
        + _pkt("certificate version 0.1\n")
        + _pkt(f"{_ZERO} {_OID} refs/heads/fix\n")
        + _pkt("push-cert-end\n")
        + b"0000"
    )
    with pytest.raises(PushRefused):
        split_push_commands(head)
    assert push_refusal_answer(head, "no") == _pkt("\x03no\n") + b"0000"


def test_a_push_may_write_branches_only_and_delete_nothing():
    check_push_commands([RefUpdate(_OID, "refs/heads/new"), RefUpdate("c" * 40, "refs/heads/old")])
    for update in (
        RefUpdate(_ZERO, "refs/heads/dev"),
        RefUpdate(_OID, "refs/tags/v1"),
        RefUpdate(_OID, "refs/pull/1/head"),
    ):
        with pytest.raises(PushRefused):
            check_push_commands([update])
    with pytest.raises(PushRefused):
        check_push_commands([])


def _packets(data: bytes) -> list[bytes]:
    """The packets of ``data``, each within git's bound, through the flush packet that ends it."""
    packets = []
    while (length := int(data[:4], 16)) != 0:
        assert 4 < length <= 65520
        packets.append(data[4:length])
        data = data[length:]
    assert data == b"0000"
    return packets


def _refused_push_of(refs: list[bytes]) -> bytes:
    head = b""
    for number, ref in enumerate(refs):
        line = f"{_ZERO} {_OID} ".encode() + ref
        line += b"\0 report-status-v2 side-band-64k" if number == 0 else b""
        head += f"{len(line) + 4:04x}".encode() + line
    return head + b"0000PACK"


def test_a_refused_push_of_many_refs_names_the_refused_ones_first_in_a_short_answer():
    # One name does not fit in the answer, and one is not UTF-8.
    refs = [b"refs/heads/b%06d" % number for number in range(5_000)]
    refs += [b"refs/tags/" + b"x" * 65300, b"refs/tags/caf\xe9"]
    answer = push_refusal_answer(_refused_push_of(refs), "refused")
    assert len(answer) < 64 << 10
    [band] = _packets(answer)
    unpack, refused, *others = _packets(band[1:])
    assert (band[:1], unpack) == (b"\x01", b"unpack ok\n")
    assert refused == b"ng refs/tags/caf\xe9 only branches may be pushed from this session\n"
    reason = b" nothing was pushed, as another ref is not allowed"
    left_out = f" (and {len(refs) - 1 - len(others)} more)".encode()
    assert len(others) > 300
    assert others == [
        b"ng " + ref + reason + (left_out if ref == refs[len(others) - 1] else b"") + b"\n"
        for ref in refs[: len(others)]
    ]


def test_a_refused_push_of_a_ref_too_long_to_name_is_an_error_git_shows():
    head = _refused_push_of([b"refs/tags/" + b"x" * 65300])
    assert push_refusal_answer(head, "refused") == _pkt("\x03refused\n") + b"0000"


@pytest.mark.parametrize(
    ("head", "answer"),
    [
        # Its ref updates broke off, so there is no whole list of refs to report on.
        (
            _pkt(f"{_ZERO} {_OID} refs/heads/a\0 report-status side-band-64k") + b"00",
            _pkt("\x03late\n") + b"0000",
        ),
        (
            _pkt(f"{_ZERO} {_OID} refs/heads/a\0 side-band-64k") + b"0000",
            _pkt("\x03late\n") + b"0000",
        ),
        (_pkt(f"{_ZERO} {_OID} refs/heads/a\0 report-status") + b"00", b"000cERR late"),
        (_pkt(f"{_ZERO} {_OID} refs/heads/a\0 side-band-64k")[:60], b"000cERR late"),
        (b"0000", b"000cERR late"),
        (b"", b"000cERR late"),
        (b"zzzz", b"000cERR late"),
    ],
)
def test_a_refusal_without_a_report_for_each_ref_is_an_error_git_shows(head, answer):
    assert push_refusal_answer(head, "late") == answer


@pytest.mark.parametrize(
    "document",
    [
        {"head": "fix/model-picker"},
        {"head": "owner:fix"},
        {"head": "Owner:fix"},
        {"issue": 7},
        [],
    ],
)
def test_a_pull_request_from_the_session_s_repository_is_allowed(document):
    check_pull_request_head(document, "owner/repo")


@pytest.mark.parametrize(
    "document",
    [
        {"head": "someone:fix"},
        {"head": ":fix"},
        {"head": "owner:other-repo:fix"},
        {"HEAD": "someone:fix"},
        {"head": ["someone:fix"]},
        {"head": "fix", "head_repo": "other-repo"},
        {"head": "owner:fix", "Head_Repo": "other-repo"},
    ],
)
def test_a_pull_request_from_another_repository_is_refused(document):
    with pytest.raises(PushRefused, match="another repository"):
        check_pull_request_head(document, "owner/repo")


# -- Git LFS --------------------------------------------------------------------

_LFS = "/info/lfs/objects/batch"


def test_a_git_lfs_request_of_the_conversation_s_repository_speaks_as_the_owner():
    for path in ("/owner/repo.git" + _LFS, "/OWNER/REPO.git" + _LFS):
        decision = _web("POST", path)
        assert decision.outcome is Outcome.CREDENTIAL
        assert decision.inspect_lfs and decision.inspect_json


@pytest.mark.parametrize(
    ("method", "path", "repo"),
    [
        ("POST", "/owner/other.git" + _LFS, _REPO),
        ("POST", "/other/repo.git" + _LFS, _REPO),
        ("POST", "/owner/repo.git" + _LFS, None),
        ("POST", "/owner/other.git/info/lfs/locks/verify", _REPO),
        # The credential goes to the one spelling that ``git lfs`` uses.
        ("POST", "/owner/repo" + _LFS, _REPO),
        ("POST", "/owner/repo.GIT" + _LFS, _REPO),
        ("POST", "/owner/repo.git/INFO/lfs/objects/batch", _REPO),
        ("POST", "/owner/repo.git/x" + _LFS, _REPO),
    ],
)
def test_git_lfs_elsewhere_goes_to_github_as_nobody(method, path, repo):
    assert _web(method, path, repo=repo).outcome is Outcome.ANONYMOUS


@pytest.mark.parametrize(
    ("method", "path", "query"),
    [
        ("GET", _LFS, ""),
        ("POST", _LFS + "/x", ""),
        ("POST", _LFS, "operation=upload"),
        # Taking or breaking a lock writes to the repository.
        ("POST", "/info/lfs/locks", ""),
        ("POST", "/info/lfs/locks/1/unlock", ""),
        ("POST", "/info/lfs/locks/verify/", ""),
        ("GET", "/info/lfs/locks", ""),
        ("GET", "/info/lfs", ""),
    ],
)
def test_the_rest_of_git_lfs_in_the_conversation_s_repository_is_refused(method, path, query):
    """Sent as nobody, ``git lfs`` met a 401 and presented the same placeholder without end."""
    decision = _web(method, "/owner/repo.git" + path, query)
    assert decision.outcome is Outcome.REFUSE
    assert decision.lfs


def test_the_locks_read_before_a_push_are_listed_as_the_owner():
    decision = _web("POST", "/owner/repo.git/info/lfs/locks/verify")
    assert decision.outcome is Outcome.CREDENTIAL
    assert not decision.inspect_json


@pytest.mark.parametrize(
    "document",
    [
        {"operation": "upload", "objects": []},
        {"operation": ["download"]},
        {"Operation": "download"},
        {},
        [],
        "download",
    ],
)
def test_only_a_git_lfs_download_is_asked_for(document):
    with pytest.raises(PushRefused):
        check_lfs_request(document)
    check_lfs_request({"operation": "download", "objects": []})


_ADDRESS = "https://objects.example/1?X-Amz-Signature=abc"


def _lfs_entry(**fields) -> dict:
    return {"objects": [{"oid": "1" * 64, "size": 3, **fields}]}


def _lfs_answer(**action) -> dict:
    return _lfs_entry(actions={"download": {"href": _ADDRESS, "expires_in": 3600, **action}})


def _relayed(answer: object) -> object:
    return json.loads(lfs_download_answer(json.dumps(answer).encode(), token="ghu_owner"))


@pytest.mark.parametrize(
    "answer",
    [
        _lfs_answer(),
        _lfs_answer(expires_at="2026-12-24T00:00:00Z"),
        _lfs_entry(error={"code": 404, "message": "gone"}),
        _lfs_entry(authenticated=True),
        {"transfer": "basic", "hash_algo": "sha256", "objects": []},
    ],
)
def test_the_signed_addresses_of_git_lfs_objects_are_passed_on(answer):
    assert _relayed(answer) == answer


@pytest.mark.parametrize(
    "answer",
    [
        _lfs_answer(note="x", header={}),
        _lfs_answer() | {"note": "x"},
        {"objects": [_lfs_answer()["objects"][0] | {"_links": {"download": {"href": "x"}}}]},
        {"objects": [_lfs_answer()["objects"][0] | {"Actions": {"download": {"href": "x"}}}]},
        _lfs_entry(actions={**_lfs_answer()["objects"][0]["actions"], "verify": {"href": "x"}}),
    ],
)
def test_only_known_fields_of_a_git_lfs_answer_are_passed_on(answer):
    """``git lfs`` also reads other names, and names in any letter case."""
    assert _relayed(answer) == _lfs_answer()


_HEADER = {"Authorization": "Basic eDp5"}


@pytest.mark.parametrize(
    "answer",
    [
        _lfs_answer(header=_HEADER),
        _lfs_answer(header={"X-Anything": "x"}),
        _lfs_answer(Header=_HEADER),
        _lfs_answer(HEADER=_HEADER),
        _lfs_answer() | {"header": _HEADER},
        _lfs_entry(_links={"download": {"href": _ADDRESS, "header": _HEADER}}),
        _lfs_entry(Actions={"Download": {"href": _ADDRESS, "header": _HEADER}}),
        _lfs_entry(actions={"verify": {"href": _ADDRESS, "header": _HEADER}}),
        _lfs_answer(href="https://x:y@objects.example/1"),
        _lfs_answer(href="http://objects.example/1"),
        _lfs_answer(href="https://objects.example/1?token=ghu_owner"),
    ],
)
def test_a_git_lfs_answer_that_could_hold_a_credential_is_withheld(answer):
    with pytest.raises(AnswerWithheld, match="could hold a credential"):
        _relayed(answer)


@pytest.mark.parametrize(
    "host", ["github.com", "GitHub.com", "github.com:443", "github.com.", "api.github.com"]
)
def test_a_git_lfs_address_at_the_relay_s_own_hosts_is_withheld(host):
    """``git lfs`` asked the relay for one as nobody, and repeated the 401 without end."""
    with pytest.raises(AnswerWithheld, match="needs a credential"):
        _relayed(_lfs_answer(href=f"https://{host}/owner/repo/object"))


@pytest.mark.parametrize(
    "answer",
    [
        _lfs_answer(expires_in="soon"),
        _lfs_answer(href="https://[broken"),
        _lfs_entry(actions={"download": "x"}),
        _lfs_entry(size=True),
        _lfs_entry(error="gone"),
        {"objects": None},
        {"objects": ["x"]},
        {},
        [],
    ],
)
def test_an_unreadable_git_lfs_answer_is_withheld(answer):
    with pytest.raises(AnswerWithheld, match="unreadable"):
        _relayed(answer)
    with pytest.raises(AnswerWithheld, match="unreadable"):
        lfs_download_answer(b"", token="ghu_owner")


@pytest.mark.parametrize(
    ("path", "accept", "expected"),
    [
        ("/owner/repo.git/info/lfs/objects/batch", "", True),
        ("/owner/repo/info/lfs/objects/batch", "", True),
        ("/owner/repo.GIT/INFO/LFS", "", True),
        ("/owner/repo.git/objects/batch", "application/vnd.git-lfs+json; charset=utf-8", True),
        ("/owner/repo.git/info/refs", "*/*", False),
        ("/owner/repo.git/info/lfsx", "", False),
    ],
)
def test_a_git_lfs_request_is_known_in_any_spelling(path, accept, expected):
    assert is_lfs_request(path=path, accept=accept) is expected


_ISSUES = "https://api.github.com/repositories/77/issues"


@pytest.mark.parametrize(
    ("path", "link", "named"),
    [
        (
            "/repos/Owner/Repo/issues",
            f'<{_ISSUES}?per_page=2&after=Y3%3D&page=2>; rel="next", <{_ISSUES}?page=1>; rel="prev", '
            f'<{_ISSUES}?page=9>; rel="last", <{_ISSUES}>; rel="first"',
            "<https://api.github.com/repos/Owner/Repo/issues?per_page=2&after=Y3%3D&page=2>; "
            'rel="next", <https://api.github.com/repos/Owner/Repo/issues?page=1>; rel="prev", '
            '<https://api.github.com/repos/Owner/Repo/issues?page=9>; rel="last", '
            '<https://api.github.com/repos/Owner/Repo/issues>; rel="first"',
        ),
        (
            # A branch in one escaped segment, in either spelling.
            "/repos/owner/repo/commits/a%2fb/check-runs",
            "<https://api.github.com/repositories/77/commits/a%2Fb/check-runs?page=2>",
            "<https://api.github.com/repos/owner/repo/commits/a%2Fb/check-runs?page=2>",
        ),
    ],
)
def test_the_pages_of_a_list_name_the_conversations_repository(path, link, named):
    assert links_by_name(link, path) == named


@pytest.mark.parametrize(
    "link",
    [
        "",
        "next",
        # Another path than the one asked for.
        "<https://api.github.com/repositories/77/pulls?page=2>",
        "<https://api.github.com/repositories/77/issues/../hooks?page=2>",
        "<https://api.github.com/repositories/77/issues%3Fx/hooks>",
        "<https://api.github.com/repositories/77>",
        "<https://api.github.com/user/repos?page=2>",
        # Not a number, or more than one.
        "<https://api.github.com/repositories/77x/issues>",
        "<https://api.github.com/repositories//issues>",
        "<https://api.github.com/repositories/77/78/issues>",
        # Another host, or an address that a client may read as one.
        "<http://api.github.com/repositories/77/issues>",
        "<https://api.github.com.example.com/repositories/77/issues>",
        "<https://api-github.com/repositories/77/issues>",
        "<https://api.github.com:444/repositories/77/issues>",
        "<https://api.github.com@example.com/repositories/77/issues>",
        "<https://example.com/https://api.github.com/repositories/77/issues>",
        # Not one whole target.
        "https://api.github.com/repositories/77/issues",
        "<https://api.github.com/repositories/77/issues",
        "<https://api.github.com/repositories/77/issues#page>",
        "<https://api.github.com/repositories/77/issues?page=<2>",
    ],
)
def test_any_other_link_is_left_as_it_is(link):
    assert links_by_name(link, "/repos/owner/repo/issues") == link


_COMMIT = "19a8e684264c8e5c7e89949c0363c4b9b86fbf06"


@pytest.mark.parametrize(
    ("asked", "pages"),
    [
        ("commits/main/check-runs", f"commits/{_COMMIT}/check-runs"),
        ("commits/a%2fb/check-suites", f"commits/{_COMMIT}/check-suites"),
        ("commits/heads/main/check-runs", "commits/heads/main/check-runs"),
        ("commits/main/statuses", "statuses/main"),
        ("commits/refs%2fheads%2Fmain/status", "status/refs%2fheads%2Fmain"),
        ("commits/heads/main/status", "status/heads/main"),
    ],
)
def test_the_pages_of_a_commits_lists_are_known_where_github_puts_them(asked, pages):
    link = f'<https://api.github.com/repositories/77/{pages}?page=2>; rel="next"'
    named = f'<https://api.github.com/repos/owner/repo/{pages}?page=2>; rel="next"'
    assert links_by_name(link, f"/repos/owner/repo/{asked}") == named


@pytest.mark.parametrize(
    ("asked", "pages"),
    [
        ("commits/main/check-runs", f"commits/{_COMMIT}/check-suites"),
        ("commits/main/check-runs", f"commits/{_COMMIT[:7]}/check-runs"),
        ("commits/main/check-runs", f"commits/{_COMMIT}/x/check-runs"),
        ("commits/main/check-runs", "commits/other/check-runs"),
        ("commits/main/check-runs", "check-runs/main"),
        ("commits/main/statuses", "statuses/other"),
        ("commits/main/statuses", "status/main"),
        ("commits/main/statuses", f"commits/{_COMMIT}/statuses"),
        ("commits/m.in/statuses", "statuses/main"),
        ("commits/main/comments", f"commits/{_COMMIT}/comments"),
        ("commits/main", f"commits/{_COMMIT}"),
        # Two branches: ``a/b`` in one escaped segment, and ``a``.
        ("commits/a%2fb/check-runs", "commits/a/b/check-runs"),
        ("commits/a%2fb", "commits/a/b"),
        ("commits/a%252fb", "commits/a%2fb"),
    ],
)
def test_another_list_of_a_commit_is_left_as_it_is(asked, pages):
    link = f"<https://api.github.com/repositories/77/{pages}?page=2>"
    assert links_by_name(link, f"/repos/owner/repo/{asked}") == link


def test_a_link_beside_the_page_of_a_list_is_left_as_it_is():
    link = (
        '<https://example.com/repositories/77/issues>; rel="help", '
        '<https://api.github.com/repositories/77/issues?page=2>; rel="next"'
    )
    assert links_by_name(link, "/repos/owner/repo/issues") == (
        '<https://example.com/repositories/77/issues>; rel="help", '
        '<https://api.github.com/repos/owner/repo/issues?page=2>; rel="next"'
    )
