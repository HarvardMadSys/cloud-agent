"""An owner's sign-in kept across their chats: what a claim carries and the restore rule.

See ``cloud_agent_shared.kept_logins``. The marker says where a chat's login
comes from: the kept version it descends from (a refresh keeps that descent),
a new sign-in to keep, or nothing, for the chat's own, which is never kept.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from cloud_agent_shared.kept_logins import (
    KEPT_LOGIN_MAX_BYTES,
    KEPT_LOGIN_NEW,
    REMEMBERED_COPIES,
    KeptLogin,
    decode_login,
    encode_login,
    is_login_document,
    keepable_vendor,
    kept_login_action,
    login_digest,
)
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

_ACCESS = "fixture-kept-access-token-" + "a" * 20
_REFRESH = "fixture-kept-refresh-token-" + "r" * 20
# On one line, as a CLI writes it.
_FILE = json.dumps(
    {"tokens": {"access_token": _ACCESS, "refresh_token": _REFRESH}, "auth_mode": "chatgpt"},
    separators=(",", ":"),
).encode()
_KEPT_DIGEST = login_digest(_FILE)
_OWN = login_digest(b"a sign-in made in this chat, or a refresh not sent yet")
_OLDER = login_digest(b"a version the chat took or gave before")
_LATER = login_digest(b"a sign-in stored after the claim was made")
_OTHERS = tuple(f"{index:064x}" for index in range(REMEMBERED_COPIES))


def _kept(data: bytes = _FILE, runtime: str = "codex", previous: tuple[str, ...] = ()) -> KeptLogin:
    return KeptLogin(
        runtime=runtime,
        state="kept",
        content=encode_login(data),
        digest=login_digest(data),
        previous=previous,
    )


def test_only_an_agent_whose_vendor_allows_it_ever_has_its_sign_in_kept():
    keepable = {runtime for runtime in SUBSCRIPTION_VENDORS if keepable_vendor(runtime)}
    assert keepable == {"codex", "grok", "muse"}
    # Anthropic and Google forbid a platform storing their sign-ins.
    for runtime in ("claude-code", "antigravity", "opencode"):
        with pytest.raises(ValidationError):
            KeptLogin(runtime=runtime, state="none")
    # Only the one file each CLI keeps its login in, never the rest of its state.
    assert {runtime: keepable_vendor(runtime).kept_login_file for runtime in keepable} == {
        "codex": "auth.json",
        "grok": "auth.json",
        "muse": "muse/auth.json",
    }


def test_a_kept_sign_in_is_its_file_and_that_files_digest():
    kept = _kept()
    assert kept.data == _FILE
    with pytest.raises(ValidationError):
        KeptLogin(runtime="codex", state="kept", content=encode_login(_FILE), digest=_OWN)
    with pytest.raises(ValidationError):
        KeptLogin(runtime="codex", state="kept", content="not base64!", digest=_KEPT_DIGEST)
    assert kept.keeping
    for state in ("none", "forgotten", "off"):
        # Nothing kept, forgotten, or keeping off, carries no file.
        with pytest.raises(ValidationError):
            KeptLogin(
                runtime="codex", state=state, content=encode_login(_FILE), digest=_KEPT_DIGEST
            )
        bare = KeptLogin(runtime="codex", state=state)
        assert bare.model_dump(mode="json") == {"runtime": "codex", "state": state}
        assert bare.secrets() == {}
        # Only while keeping is on does a turn's end give a new or changed login.
        assert bare.keeping is (state != "off")
    # What crosses a wire parses back to the same claim.
    assert KeptLogin.model_validate(kept.model_dump(mode="json")) == kept


def test_a_login_is_one_small_file():
    largest = b"x" * KEPT_LOGIN_MAX_BYTES
    assert decode_login(encode_login(largest)) == largest
    for content in ("", encode_login(largest + b"x"), "a$b=", "YQ"):
        with pytest.raises(ValueError):
            decode_login(content)


def test_only_a_whole_login_file_is_ever_sent():
    assert is_login_document(_FILE)
    deep = b'{"a":' * 30_000 + b"1" + b"}" * 30_000
    # Cut short while its CLI rewrites it, emptied, or no login at all.
    for data in (_FILE[: len(_FILE) // 2], b"", b" ", b"{}", b"[]", b'"token"', b"\xff\xfe", deep):
        assert not is_login_document(data), data[:20]


def test_the_file_never_shows_in_a_repr_and_is_masked_whole_or_token_by_token():
    kept = _kept()
    shown = repr(kept) + str(kept)
    assert kept.content not in shown and _ACCESS not in shown
    redactor = SecretRedactor(kept.secrets())
    for printed in (kept.content, _FILE.decode(), _ACCESS, _REFRESH):
        assert printed not in redactor.text(f"the agent printed {printed} here")
    # Words and flags of the file are not secrets.
    assert redactor.text("auth_mode chatgpt") == "auth_mode chatgpt"


def test_a_file_that_is_no_login_never_breaks_a_claim_or_floods_the_redactor():
    # It comes out of a sandbox: nested past the parser's depth, it is no login.
    deep = _kept(b"[" * 30_000 + b"]" * 30_000)
    assert set(deep.secrets()) == {"kept-login:codex", "kept-login-file:codex"}
    wide = _kept(("[" + ",".join(f'"{index:030d}"' for index in range(1000)) + "]").encode())
    tokens = [name for name in wide.secrets() if name.startswith("kept-login-token:")]
    assert len(tokens) == 32
    # Not text at all: the file as base64 only.
    assert set(_kept(b"\xff\xfe\x00binary").secrets()) == {"kept-login:codex"}


@pytest.mark.parametrize(
    ("current", "marker", "action"),
    [
        # The chat holds the kept one: recorded, where it was not.
        (_KEPT_DIGEST, None, "mark"),
        (_KEPT_DIGEST, _KEPT_DIGEST, None),
        # No login in the chat: the kept one.
        (None, None, "restore"),
        # The owner signed in here to keep it: it replaces the kept one at the turn's end.
        (_OWN, KEPT_LOGIN_NEW, None),
        # The chat's own, signed in where nothing was kept: never replaced.
        (_OWN, None, None),
        # A refresh of the kept one this chat has not sent yet.
        (_OWN, _KEPT_DIGEST, None),
        # Older than the kept one, or a refresh of a version since replaced.
        (_OLDER, _OLDER, "restore"),
        (_OWN, _OLDER, "restore"),
        # Given to the control plane after it read the kept one for this claim.
        (_LATER, _LATER, None),
        (_OWN, _LATER, None),
    ],
)
def test_a_kept_sign_in_is_taken_in_unless_the_chats_is_newer_or_its_own(current, marker, action):
    assert kept_login_action(_kept(previous=(_OLDER,)), current, marker) == action


@pytest.mark.parametrize(
    ("state", "current", "marker", "action"),
    [
        # The chat's own, and a sign-in made here to keep: both stay.
        ("forgotten", _OWN, None, None),
        ("forgotten", _OWN, KEPT_LOGIN_NEW, None),
        # A login that descends from a kept one goes, refreshed or not.
        ("forgotten", _OWN, _OLDER, "forget"),
        ("off", _OWN, _OLDER, "forget"),
        # Signed in here after the claim was made: it stays.
        ("forgotten", _LATER, _LATER, None),
    ],
)
def test_a_forgotten_sign_in_or_keeping_off_leaves_each_chat_whose_login_descends_from_it(
    state, current, marker, action
):
    # Off: the deployment stopped keeping the agent's sign-ins, as if each were forgotten.
    kept = KeptLogin(runtime="codex", state=state, previous=(_OLDER,))
    assert kept_login_action(kept, current, marker) == action


def test_a_full_history_never_keeps_a_forgotten_login_nor_puts_an_older_one_back() -> None:
    # The oldest copies are gone from the list, so the chat's may be older or newer.
    forgotten = KeptLogin(runtime="codex", state="forgotten", previous=_OTHERS)
    assert kept_login_action(forgotten, _OLDER, _OLDER) == "forget"
    assert kept_login_action(_kept(previous=_OTHERS), _LATER, _LATER) is None


@pytest.mark.parametrize(
    ("current", "marker", "action"),
    [
        (_OWN, KEPT_LOGIN_NEW, None),
        # A login that descends from a kept one is kept again, as a new sign-in.
        (_OLDER, _OLDER, "renew"),
        # A marker with no login left goes.
        (None, _OLDER, "forget"),
    ],
)
def test_with_nothing_kept_a_login_that_was_kept_is_kept_again(current, marker, action):
    # Never kept, or undecryptable since the key changed.
    nothing = KeptLogin(runtime="codex", state="none")
    assert kept_login_action(nothing, current, marker) == action
