"""What the GitHub relay lets a conversation do as its owner. Pure decisions, no I/O.

GitHub cannot narrow a user token to chosen repositories, so this module does. A
request about a repository of the conversation that is allowed is sent with
the owner's token (``CREDENTIAL``), as are the reads ``gh`` makes first
(``_ACCOUNT_READS``). A request about anything else is forwarded with no
credential (``ANONYMOUS``). GraphQL, which can name any repository, and
everything not allowed on a repository of the conversation are refused
(``REFUSE``), including any path GitHub could route differently from these rules.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

#: The two names the relay answers for. Everything else on GitHub
#: (``codeload``, ``raw.githubusercontent.com``, release assets) is reached
#: directly over the public egress, anonymously, as before.
WEB_HOST = "github.com"
API_HOST = "api.github.com"
RELAY_HOSTS = frozenset({WEB_HOST, API_HOST})

GRAPHQL_REFUSAL = (
    "GitHub GraphQL is not available from Cloud Agent sessions: a GraphQL "
    "request can name any repository, and this session may only act on its own. "
    "Use the REST API instead, for example `gh api repos/{owner}/{repo}/pulls`."
)


class Outcome(Enum):
    """What the relay does with one request."""

    CREDENTIAL = "credential"
    ANONYMOUS = "anonymous"
    REFUSE = "refuse"


@dataclass(frozen=True)
class Decision:
    """The outcome, why, and what the relay must still check or record."""

    outcome: Outcome
    reason: str = ""
    #: A ``git-receive-pack`` body: its ref updates are checked before the pack
    #: is forwarded (:func:`check_push_commands`).
    inspect_push: bool = False
    #: ``POST /repos/{owner}/{repo}/pulls``: GitHub's answer is recorded as the
    #: conversation's pull request, and the body's head must be in this repository.
    records_pull_request: bool = False
    #: ``POST /repos/{owner}/{repo}/git/refs``: the body's ``ref`` must be a branch.
    inspect_ref_creation: bool = False
    #: A Git LFS request: ``git lfs`` shows the reason of a refusal only from a JSON answer.
    lfs: bool = False
    #: A Git LFS batch request: the body must ask for a download
    #: (:func:`check_lfs_request`), and GitHub's answer is written out again
    #: from what may be relayed (:func:`lfs_download_answer`).
    inspect_lfs: bool = False
    #: Canonical ``owner/name`` from the conversation's repository set when ``CREDENTIAL`` matched one.
    repo: str | None = None

    @property
    def inspect_json(self) -> bool:
        """Whether the relay reads the JSON body, and sends GitHub only what it read."""
        return self.records_pull_request or self.inspect_ref_creation or self.inspect_lfs


_NAME = r"[A-Za-z0-9_.-]{1,100}"
_SMART_HTTP = re.compile(
    rf"^/(?P<owner>{_NAME})/(?P<repo>{_NAME}?)(?:\.git)?/"
    r"(?P<service>info/refs|git-upload-pack|git-receive-pack)$"
)
#: GitHub answers ``git lfs`` only with the ``.git``.
_LFS = re.compile(rf"^/(?P<owner>{_NAME})/(?P<repo>{_NAME}\.git)/info/lfs(?P<rest>/.*)?$")
_API_REPO = re.compile(rf"^/repos/(?P<owner>{_NAME})/(?P<repo>{_NAME})(?P<rest>/.*)?$")

#: Writes the owner's token may make in the conversation's repository: the
#: work of opening, updating, reviewing, checking and merging a pull request,
#: and of the issues around it. Matched against the path after
#: ``/repos/{owner}/{repo}``. Anything not listed is refused.
#:
#: Rerunning or cancelling a workflow run is listed; dispatching a workflow is
#: not. A rerun acts on a run that already exists, with the workflow file that
#: run already used. A dispatch starts any workflow that takes one, a deploy or
#: a release, on whatever ref the caller names, with that workflow's secrets.
_N = r"[0-9]+"
_WRITE_ALLOWLIST: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = tuple(
    (frozenset(methods), re.compile(f"^{pattern}$"))
    for methods, pattern in (
        ({"POST"}, r"/pulls"),
        ({"PATCH"}, rf"/pulls/{_N}"),
        ({"PUT"}, rf"/pulls/{_N}/(merge|update-branch)"),
        ({"POST", "DELETE"}, rf"/pulls/{_N}/requested_reviewers"),
        ({"POST"}, rf"/pulls/{_N}/reviews"),
        ({"PUT", "DELETE"}, rf"/pulls/{_N}/reviews/{_N}"),
        ({"POST", "PUT"}, rf"/pulls/{_N}/reviews/{_N}/(events|dismissals)"),
        ({"POST"}, rf"/pulls/{_N}/comments(/{_N}/replies)?"),
        ({"PATCH", "DELETE"}, rf"/pulls/comments/{_N}"),
        ({"POST"}, r"/issues"),
        ({"PATCH"}, rf"/issues/{_N}"),
        ({"POST"}, rf"/issues/{_N}/comments"),
        ({"PATCH", "DELETE"}, rf"/issues/comments/{_N}"),
        ({"POST", "PUT", "DELETE"}, rf"/issues/{_N}/labels(/[^/]+)?"),
        ({"POST", "DELETE"}, rf"/issues/{_N}/assignees"),
        ({"POST"}, rf"/(issues|pulls)/({_N}|comments/{_N})/reactions"),
        ({"POST"}, r"/statuses/[0-9a-fA-F]{40}"),
        ({"POST"}, r"/check-runs"),
        ({"PATCH"}, rf"/check-runs/{_N}"),
        ({"POST"}, rf"/check-suites/{_N}/rerequest"),
        ({"POST"}, rf"/actions/runs/{_N}/(rerun|rerun-failed-jobs|cancel)"),
        ({"POST"}, rf"/actions/jobs/{_N}/rerun"),
        ({"POST"}, r"/git/(blobs|trees|commits|refs)"),
        ({"PATCH"}, r"/git/refs/heads/.+"),
        ({"POST"}, r"/merges"),
    )
)


def _denied(*paths: str) -> re.Pattern[str]:
    """A read of any of ``paths``, or of anything under one."""
    return re.compile(rf"^/({'|'.join(paths)})(\.[^/]*)?(/|$)", re.IGNORECASE)


#: Reads the owner's token may not make even in its own repository, each with
#: the reason the agent is told. The first that matches gives it.
#:
#: The decision reads the decoded path, so a name GitHub receives as one
#: escaped segment (an environment ``prod%2Feu``, a branch ``release%2F1.x``)
#: arrives here as several: a name in a denied path matches ``.+``, never
#: ``[^/]+``. A denied word also matches with a format suffix (``hooks.json``),
#: which GitHub's router may accept, and in any letter case.
_DENIED_READS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        # They describe or reach the repository's administration and secrets.
        _denied(
            r"hooks",
            r"keys",
            r"invitations",
            r"collaborators/.+/permission",
            r"actions/(organization-)?(secrets|variables)",
            r"actions/(permissions|policies|runners|oidc)",
            r"actions/cache/retention-limit",
            r"secrets",
            r"variables",
            r"environments",
            r"dependabot/secrets",
            r"codespaces/secrets",
            r"secret-scanning",
            r"branches/.+/protection",
            r"rulesets",
            r"rules/branches",
            r"tags/protection",
            r"autolinks",
            r"teams",
            r"traffic",
            r"interaction-limits",
            r"automated-security-fixes",
            r"code-security-configuration",
            r"code-quality/setup",
            r"copilot/code-review/settings",
            r"immutable-releases",
            r"pages/(deployments|health)",
            r"deployments/.+/statuses",
        ),
        "a repository's administration and secrets are not relayed",
    ),
    (
        # Unpublished vulnerability data: draft advisories and the alerts that
        # describe what is exploitable here. No pull request's work reads them.
        _denied(r"security-advisories", r"code-scanning", r"dependabot", r"vulnerability-alerts"),
        "a repository's security alerts and advisories are not relayed",
    ),
    (
        # ``main...user:branch`` and ``main...user:repo:branch`` compare with a
        # branch of another repository in the fork network, which the owner's
        # token may read where this session may not. A ref name cannot hold
        # ``:``, so no comparison within the repository is lost.
        re.compile(r"^/compare(\.[^/]*)?/.*:", re.IGNORECASE | re.DOTALL),
        "comparing with another repository is not relayed",
    ),
)


def _denied_read(rest: str) -> str | None:
    """Why a read of ``rest`` in the conversation's repository is refused; ``None`` if not."""
    return next((reason for denied, reason in _DENIED_READS if denied.match(rest)), None)


def _as_lenient_router_reads(rest: str) -> str:
    """``rest`` as a router would read it that trims a segment and drops its ``;`` parameters.

    GitHub's router most likely answers ``hooks%20`` or ``hooks;x`` with a 404,
    but these rules must not depend on that, so a path is also read this way:
    for its empty and dot segments, and for the reads denied. Whitespace and
    ``;`` themselves are not refused: a label (``good first issue``), a file in
    the contents API and a branch (``a;b``) may hold them. A write the
    allowlist holds is matched as sent; where a segment may hold them, a
    lenient router reads another label or branch in the same place.
    """
    return "/".join(segment.split(";", 1)[0].strip() for segment in rest.split("/"))


#: Non-repository endpoints answered with the owner's token: who am I, and how
#: much quota is left. ``gh`` asks both before it does anything.
_ACCOUNT_READS = frozenset({"/user", "/rate_limit"})


def _matched_repo(owner: str, repo: str, session_repos: Sequence[str]) -> str | None:
    """Return the matched canonical ``owner/name`` from ``session_repos``, or ``None``."""
    if not session_repos:
        return None
    name = repo[:-4] if repo.lower().endswith(".git") else repo
    target = f"{owner}/{name}".casefold()
    for allowed in session_repos:
        if allowed and target == allowed.casefold():
            return allowed
    return None


def _normalize_session_repos(
    session_repo: str | None, session_repos: Collection[str]
) -> tuple[str, ...]:
    if session_repos:
        return tuple(repo for repo in session_repos if repo)
    if session_repo:
        return (session_repo,)
    return ()


def decide(
    *,
    host: str,
    method: str,
    path: str,
    query: str,
    session_repo: str | None = None,
    session_repos: Collection[str] = (),
) -> Decision:
    """Classify one request the relay received for ``host``.

    ``path`` is the decoded path and ``query`` the query string as it is sent.
    ``session_repo`` / ``session_repos`` name the conversation's ``owner/name``
    set (empty for a temporary workspace, which never speaks as anyone).
    """
    method = method.upper()
    allowed_repos = _normalize_session_repos(session_repo, session_repos)
    if any(unicodedata.category(char) == "Cc" for char in path):
        # No name GitHub routes by holds one. A server that drops one reads
        # ``hoo\x00ks`` as ``hooks``, and the rules' ``$`` matches before a
        # final line feed, which GitHub would then receive.
        return Decision(Outcome.REFUSE, "a control character in a path is not relayed")
    if host == WEB_HOST:
        return _decide_web(method=method, path=path, query=query, session_repos=allowed_repos)
    if host == API_HOST:
        return _decide_api(method=method, path=path, query=query, session_repos=allowed_repos)
    return Decision(Outcome.REFUSE, f"the GitHub relay does not serve {host!r}")


def _decide_web(*, method: str, path: str, query: str, session_repos: Sequence[str]) -> Decision:
    lfs = _LFS.match(path)
    if lfs is not None:
        matched_lfs = _matched_repo(lfs["owner"], lfs["repo"], session_repos)
        if matched_lfs is not None:
            return replace(
                _decide_lfs(method=method, rest=lfs["rest"] or "", query=query),
                repo=matched_lfs,
            )
    match = _SMART_HTTP.match(path)
    matched = (
        _matched_repo(match["owner"], match["repo"], session_repos) if match is not None else None
    )
    if match is None or matched is None:
        # A web page, or another repository: as nobody.
        return Decision(Outcome.ANONYMOUS)
    service = match["service"]
    if service == "info/refs":
        wanted = parse_qs(query).get("service", [""])
        if method not in {"GET", "HEAD"} or wanted[0] not in {
            "git-upload-pack",
            "git-receive-pack",
        }:
            return Decision(Outcome.REFUSE, "only git's smart HTTP protocol is relayed")
        return Decision(Outcome.CREDENTIAL, repo=matched)
    if method != "POST":
        return Decision(Outcome.REFUSE, "only git's smart HTTP protocol is relayed")
    if service == "git-receive-pack":
        return Decision(Outcome.CREDENTIAL, inspect_push=True, repo=matched)
    return Decision(Outcome.CREDENTIAL, repo=matched)


def _decide_lfs(*, method: str, rest: str, query: str) -> Decision:
    """A Git LFS request about the conversation's repository.

    Downloads, and the list of locks that ``git lfs`` reads before each push. The
    rest is refused here: sent as nobody, GitHub answers 401, and ``git lfs``
    presents the same placeholder again without end.
    """
    if method == "POST" and not query:
        if rest == "/objects/batch":
            return Decision(Outcome.CREDENTIAL, lfs=True, inspect_lfs=True)
        if rest == "/locks/verify":
            return Decision(Outcome.CREDENTIAL, lfs=True)
    return Decision(
        Outcome.REFUSE, "only downloads and the list of locks are relayed for Git LFS", lfs=True
    )


def _decide_api(*, method: str, path: str, query: str, session_repos: Sequence[str]) -> Decision:
    if path.rstrip("/") == "/graphql":
        return Decision(Outcome.REFUSE, GRAPHQL_REFUSAL)
    if path in _ACCOUNT_READS and method in {"GET", "HEAD"}:
        return Decision(Outcome.CREDENTIAL)
    match = _API_REPO.match(path)
    matched = (
        _matched_repo(match["owner"], match["repo"], session_repos) if match is not None else None
    )
    if match is None or matched is None:
        return Decision(Outcome.ANONYMOUS)
    rest = match["rest"] or ""
    lenient = _as_lenient_router_reads(rest)
    if "//" in rest or "//" in lenient:
        # GitHub's router collapses an empty segment, so ``//hooks`` would reach
        # ``/hooks`` there while matching nothing denied here.
        return Decision(Outcome.REFUSE, "an empty path segment is not relayed")
    if any(segment in {".", ".."} for segment in lenient.split("/")):
        # The relay refuses a dot segment before any of this (``relays.github.relay``),
        # but read leniently, ``..;x`` and ``.. `` are one: a branch's
        # ``git/refs/heads/..;x/tags/v1`` would update a tag.
        return Decision(Outcome.REFUSE, "a dot segment is not relayed")
    if "\\" in rest:
        # Every rule here splits on ``/`` alone. A server that also splits on
        # ``\`` and resolves dot segments reads ``x\..\hooks`` as ``hooks``, and
        # ``..\..\other/repo`` as another repository. The owner and repository
        # names cannot hold one, so this is every backslash in the path.
        return Decision(Outcome.REFUSE, "a backslash in a path is not relayed")
    if method in {"GET", "HEAD"}:
        refusal = _denied_read(rest) or _denied_read(lenient)
        if refusal is not None:
            return Decision(Outcome.REFUSE, refusal)
        return Decision(Outcome.CREDENTIAL, repo=matched)
    for methods, pattern in _WRITE_ALLOWLIST:
        if method in methods and pattern.match(rest):
            return _allowed_write(method, rest, query, repo=matched)
    return Decision(
        Outcome.REFUSE,
        f"{method} {rest or '/'} is not something this session may do to its repository",
    )


def _allowed_write(method: str, rest: str, query: str, *, repo: str) -> Decision:
    """An allowlisted write, with what of its body the relay must check first."""
    decision = Decision(
        Outcome.CREDENTIAL,
        records_pull_request=(method == "POST" and rest == "/pulls"),
        inspect_ref_creation=(method == "POST" and rest == "/git/refs"),
        repo=repo,
    )
    if query and decision.inspect_json:
        # GitHub may read a parameter from the query string as from the body,
        # so a query could say what the body the relay checked does not.
        return Decision(Outcome.REFUSE, f"a query string is not relayed with {method} {rest}")
    return decision


# -- pages of a list --------------------------------------------------------

#: One target of a ``Link`` header that names a repository by its number, as GitHub writes them.
_NUMBERED_TARGET = re.compile(
    rf"<https://{re.escape(API_HOST)}/repositories/[0-9]+(?P<rest>/[^<>?#]*)(?P<query>\?[^<>#]*)?>"
)
_ESCAPE = re.compile(r"%[0-9a-fA-F]{2}")
_COMMIT_LIST = re.compile(r"/commits/(?P<ref>.+)/(?P<list>check-runs|check-suites|status|statuses)")


def _escapes_alike(path: str) -> str:
    """``path`` with its escapes in one letter case. They stay escapes: ``a%2Fb`` is not ``a/b``."""
    return _ESCAPE.sub(lambda escape: escape[0].upper(), path)


def _pages_of(rest: str) -> re.Pattern[str]:
    """The paths under which GitHub gives the other pages of the list at ``rest``.

    That is ``rest`` itself for most. The checks of a branch go on under its commit, and the
    statuses of a ref under ``/statuses/{ref}``.
    """
    paths = [re.escape(rest)]
    if (asked := _COMMIT_LIST.fullmatch(rest)) is not None:
        if asked["list"].startswith("check-"):
            paths.append(f"/commits/[0-9a-f]{{40}}/{asked['list']}")
        else:
            paths.append(re.escape(f"/{asked['list']}/{asked['ref']}"))
    return re.compile("|".join(paths))


def links_by_name(link: str, path: str) -> str:
    """A ``Link`` header of GitHub's answer to ``path``, naming its repository as ``path`` does.

    GitHub names the repository of a list's other pages by number. The policy knows a repository
    only by name, so a request for such a page would go out as nobody. ``path`` is the path as it
    was sent, of a request about the conversation's repository. Only a target that is a page of
    that same list is changed. Nothing is allowed by it: a request for the new address is decided
    like any other.
    """
    asked = _API_REPO.match(path)
    if asked is None:
        return link
    owner, repo = asked["owner"], asked["repo"]
    pages = _pages_of(_escapes_alike(asked["rest"] or ""))

    def named(target: re.Match[str]) -> str:
        if pages.fullmatch(_escapes_alike(target["rest"])) is None:
            return target[0]
        query = target["query"] or ""
        return f"<https://{API_HOST}/repos/{owner}/{repo}{target['rest']}{query}>"

    return _NUMBERED_TARGET.sub(named, link)


# -- git push ---------------------------------------------------------------

_ZERO_OID = re.compile(r"^0+$")
_OID = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
#: The ref-update section of a push is a few lines per ref; anything this large
#: before the flush packet is not a push the relay will read on.
MAX_PUSH_COMMAND_BYTES = 1 << 20


class PushRefused(Exception):
    """A push or request body the relay will not forward, with the reason the agent is shown."""


class RefsRefused(PushRefused):
    """A well-formed push that names a ref this session may not update."""


@dataclass(frozen=True)
class RefUpdate:
    """What one ``<old> <new> <ref>`` line of a push writes, and where."""

    new: str
    ref: str


def split_push_commands(data: bytes) -> tuple[list[RefUpdate], int] | None:
    """Read the ref updates at the head of a ``git-receive-pack`` body.

    Returns the updates and how many bytes of ``data`` they took, through the
    flush packet that ends them, or ``None`` if ``data`` does not hold the
    whole section yet. Raises :class:`PushRefused` for anything that is not a
    well-formed command section.
    """
    offset = 0
    updates: list[RefUpdate] = []
    while True:
        if len(data) - offset < 4:
            return None
        try:
            length = int(data[offset : offset + 4], 16)
        except ValueError as exc:
            raise PushRefused("the push is not in git's pkt-line format") from exc
        if length == 0:
            return updates, offset + 4
        if length < 4:
            raise PushRefused("the push is not in git's pkt-line format")
        if len(data) - offset < length:
            return None
        line = data[offset + 4 : offset + length]
        offset += length
        # Capabilities follow a NUL on the first command; a trailing LF is optional.
        # A name that is not UTF-8 is kept, so that a refusal can name the ref as it was sent.
        text = line.split(b"\0", 1)[0].rstrip(b"\n").decode("utf-8", "surrogateescape")
        if text.startswith("shallow "):
            continue
        parts = text.split(" ")
        if len(parts) != 3 or not _OID.match(parts[0]) or not _OID.match(parts[1]):
            raise PushRefused("the push names a ref update git does not send")
        updates.append(RefUpdate(new=parts[1], ref=parts[2]))


def _ref_refusal(update: RefUpdate) -> str | None:
    """Why this session may not make ``update``; ``None`` for one it may make.

    Without the ref's name, so that it fits in a packet beside a ref of any length.
    """
    if _ZERO_OID.match(update.new):
        return "deleting a branch or tag is not allowed from this session"
    if not update.ref.startswith("refs/heads/") or update.ref == "refs/heads/":
        return "only branches may be pushed from this session"
    return None


def check_push_commands(updates: list[RefUpdate]) -> None:
    """Refuse a push that deletes a ref or writes anything but a branch.

    Which branch is not decided here: like a local push, that is the
    repository's branch protection to decide. A force push of a branch is
    allowed, because an agent rebasing its own branch is ordinary work.
    """
    if not updates:
        raise PushRefused("the push updates no ref")
    for update in updates:
        refusal = _ref_refusal(update)
        if refusal is not None:
            raise RefsRefused(refusal)


#: The most bytes of refs, with their reasons, a report of a refused push lists. The report then
#: fits in one packet, which holds 65,516 bytes.
_MAX_REPORT_BYTES = 32 << 10


def _pkt(data: bytes) -> bytes:
    return f"{len(data) + 4:04x}".encode() + data


def _push_capabilities(head: bytes) -> frozenset[bytes]:
    """What the client asked for in the first command of a push; empty if it has not arrived.

    A push from a shallow checkout, as a sandbox's is, names its shallow commits before that.
    """
    offset = 0
    while True:
        try:
            length = int(head[offset : offset + 4], 16)
        except ValueError:
            return frozenset()
        line = head[offset + 4 : offset + length]
        if length < 4 or len(line) < length - 4:
            return frozenset()
        if not line.startswith(b"shallow "):
            return frozenset(line.partition(b"\0")[2].split())
        offset += length


def _report_status(head: bytes, reason: str) -> bytes | None:
    """Git's report of a push that changed no ref, or ``None`` if it can name none of its refs.

    A push is refused whole, so an allowed ref beside a refused one is reported too. The refused
    ones come first, and past :data:`_MAX_REPORT_BYTES` the last one listed says how many are left
    out: git shows for those that the remote reported no status.
    """
    try:
        split = split_push_commands(head)
    except PushRefused:
        return None
    if split is None or not split[0]:
        return None
    refusals = [(update.ref, _ref_refusal(update)) for update in split[0]]
    if any(refusal for _, refusal in refusals):
        reason = "nothing was pushed, as another ref is not allowed"
    refusals.sort(key=lambda each: each[1] is None)
    lines: list[bytes] = []
    size = 0
    for ref, refusal in refusals:
        line = f"ng {ref} {refusal or reason}".encode("utf-8", "surrogateescape")
        if size + len(line) <= _MAX_REPORT_BYTES:
            size += len(line)
            lines.append(line)
    if not lines:
        return None
    if left_out := len(refusals) - len(lines):
        lines[-1] += f" (and {left_out} more)".encode()
    return _pkt(b"unpack ok\n") + b"".join(_pkt(line + b"\n") for line in lines) + b"0000"


def push_refusal_answer(head: bytes, reason: str) -> bytes:
    """The body of a ``git-receive-pack`` answer that makes git show why a push was refused.

    ``head`` is what arrived of the push, decompressed. The client reads the
    form it asked for there: a status for each ref, on a side band or without
    one, or only an error.
    """
    capabilities = _push_capabilities(head)
    side_band = b"side-band-64k" in capabilities
    if capabilities & {b"report-status", b"report-status-v2"}:
        report = _report_status(head, reason)
        if report is not None:
            return _pkt(b"\x01" + report) + b"0000" if side_band else report
    if side_band:
        return _pkt(b"\x03" + reason.encode() + b"\n") + b"0000"
    return _pkt(b"ERR " + reason.encode())


def check_ref_creation(ref: object) -> None:
    """``POST git/refs`` may create a branch, never a tag or another ref."""
    if not isinstance(ref, str) or not ref.startswith("refs/heads/") or ref == "refs/heads/":
        raise PushRefused("only branches may be created from this session")


def check_pull_request_head(document: object, session_repo: str) -> None:
    """``POST pulls`` may offer only a branch of the conversation's repository.

    ``owner:branch`` with another owner, and ``head_repo``, name a repository of the fork
    network, whose diff the owner's token may read where this session may not. With this
    repository's owner and no ``head_repo``, GitHub reads the branch from this repository.
    Names are compared in any letter case, as a body that names one twice is refused.
    """
    if not isinstance(document, dict):
        return
    fields = {key.casefold(): value for key, value in document.items()}
    head = fields.get("head")
    # A branch name cannot hold ``:``, so a second one is another form of naming a repository.
    owner, colon, branch = head.partition(":") if isinstance(head, str) else ("", "", "")
    elsewhere = colon and (
        owner.casefold() != session_repo.partition("/")[0].casefold() or ":" in branch
    )
    if elsewhere or "head_repo" in fields or not isinstance(head, str | None):
        raise PushRefused(
            "a pull request from another repository is not relayed: "
            "name a branch of this repository as `head`, without `head_repo`"
        )


# -- Git LFS ----------------------------------------------------------------


#: A Git LFS address in any spelling, of any repository.
_LFS_ADDRESS = re.compile(r"/info/lfs(/|$)", re.IGNORECASE)
LFS_MEDIA_TYPE = "application/vnd.git-lfs+json"


def is_lfs_request(*, path: str, accept: str) -> bool:
    """Whether ``git lfs`` sent a request, by its address or by the answer it asks for.

    This decides only how a refusal is told, never whether the credential goes along.
    """
    return _LFS_ADDRESS.search(path) is not None or LFS_MEDIA_TYPE in accept.lower()


class AnswerWithheld(Exception):
    """An answer of GitHub's that the relay will not pass on, with the reason the agent is shown."""


def check_lfs_request(document: object) -> None:
    """A Git LFS batch request may ask only for downloads.

    The answer to an upload may tell the client to send a header of its own to
    GitHub, an ``Authorization`` among them, and no credential that GitHub
    accepts enters a sandbox. An upload also writes to the repository without
    naming a ref, so nothing in it could be checked as a push is.
    """
    operation = document.get("operation") if isinstance(document, dict) else None
    if operation == "upload":
        raise PushRefused(
            "uploading Git LFS objects is not available from this session. git lfs asks to upload "
            "each object that the pushed commits add or restore, also one GitHub already has, so "
            "this push cannot be made here. Commit the file without Git LFS, or leave the push to "
            "the repository's owner."
        )
    if operation != "download":
        raise PushRefused("only a Git LFS download is relayed")


_LFS_UNREADABLE = (
    "GitHub's answer about these Git LFS objects is unreadable, so it is not passed on"
)
_LFS_AT_GITHUB = (
    "GitHub's answer about these Git LFS objects names an address that needs a credential this "
    "session does not have, so it is not passed on. The files stay pointers in this session."
)
_LFS_HOLDS_MORE = (
    "GitHub's answer about these Git LFS objects holds more than their signed addresses, and "
    "could hold a credential, so it is not passed on. The files stay pointers in this session."
)


def lfs_download_answer(answer: bytes, *, token: str) -> bytes:
    """What ``git lfs`` is given of GitHub's answer to a download: signed addresses.

    Built from the fields named here, so a client that reads the protocol more
    loosely than these rules finds nothing they did not read. The protocol lets a
    server name headers for the client to send with an address. Without them the
    address would fail for no visible reason, so an answer that names any is
    withheld whole.
    """
    try:
        document = json.loads(answer, object_pairs_hook=_without_headers)
        written = {
            **_fields(document, transfer=str, hash_algo=str),
            "objects": [_lfs_object(entry) for entry in document["objects"]],
        }
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise AnswerWithheld(_LFS_UNREADABLE) from None
    relayed = json.dumps(written).encode()
    if token.encode() in relayed:
        raise AnswerWithheld(_LFS_HOLDS_MORE)
    return relayed


def _without_headers(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object of an answer that names no header, whatever the letter case of the key."""
    if any(key.casefold() in {"header", "headers"} and value for key, value in pairs):
        raise AnswerWithheld(_LFS_HOLDS_MORE)
    return dict(pairs)


def _fields(document: dict[str, Any], **kinds: type) -> dict[str, Any]:
    """The fields named that ``document`` holds, each of the type given."""
    found = {name: document[name] for name in kinds if document.get(name) is not None}
    if any(type(value) is not kinds[name] for name, value in found.items()):
        raise TypeError("a field of another type")
    return found


def _lfs_object(entry: dict[str, Any]) -> dict[str, Any]:
    written = _fields(entry, oid=str, size=int, authenticated=bool)
    if (error := entry.get("error")) is not None:
        written["error"] = _fields(error, code=int, message=str)
    if (step := (entry.get("actions") or {}).get("download")) is not None:
        address = urlsplit(step["href"])
        if address.scheme != "https" or "@" in address.netloc:
            raise AnswerWithheld(_LFS_HOLDS_MORE)
        # Such an address comes back to the relay, which sends it as nobody. ``git lfs`` repeats
        # the 401 it then gets without end.
        if (address.hostname or "").rstrip(".") in RELAY_HOSTS:
            raise AnswerWithheld(_LFS_AT_GITHUB)
        written["actions"] = {
            "download": _fields(step, href=str, expires_at=str, expires_in=int),
        }
    return written
