"""A failed turn names the title of a proxy's error page, never its markup."""

from __future__ import annotations

import time
from typing import Any

import pytest
from tests.unit.test_agent_runner import _Control
from tests.unit.test_turn_stream_endings import _relay

from cloud_agent_host.cli_events.error_pages import without_page
from cloud_agent_host.cli_events.normalized_event import cut_by_runner
from cloud_agent_host.runtimes.acp.failures import grok_error
from cloud_agent_shared.secret_redaction import SecretRedactor

_TITLE = "models.example | 520: Web server is returning an unknown error"
#: As Cloudflare writes it: conditional comments come before the title.
_PAGE = (
    "<!DOCTYPE html>\n"
    + "".join(
        f'<!--[if IE {version}]>    <html class="no-js ie{version} oldie" lang="en-US"> <![endif]-->\n'
        for version in (6, 7, 8)
    )
    + '<!--[if gt IE 8]><!--> <html class="no-js" lang="en-US"> <!--<![endif]-->\n<head>\n'
    + '<meta http-equiv="X-UA-Compatible" content="IE=Edge" />\n' * 6
    + f"<title>{_TITLE}</title>\n</head>\n<body><h1>Error</h1>{'<p>More.</p>' * 400}</body></html>"
)
_FAILED = {"kind": "result", "status": "failed", "exit_code": 1}
_NGINX = "<html>\r\n<head><title>502 Bad Gateway</title></head>\r\n<body></body>\r\n</html>\r\n"


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        pytest.param(
            f"unexpected status 520 <unknown status code>: {_PAGE}, url: https://models.example",
            f"unexpected status 520 <unknown status code>: {_TITLE}",
            id="codex",
        ),
        pytest.param(f"520 {_PAGE}", f"520: {_TITLE}", id="pi"),
        pytest.param(_PAGE, _TITLE, id="opencode"),
        pytest.param(_NGINX, "502 Bad Gateway", id="nginx"),
        pytest.param("<html><title>A &amp;\n B</title>", "A & B", id="entity"),
        pytest.param(
            "<html><body>no</body>", "the model provider answered with a web page", id="no title"
        ),
        pytest.param(
            "API error (status 520): <!DOCTYPE html>",
            "API error (status 520): the model provider answered with a web page",
            id="first line only",
        ),
        pytest.param("<html><h1>Down</h1></html>", "the model provider answered with a web page"),
        pytest.param(
            '502 {"error":{"message":"<!DOCTYPE html>\\n<html>\\n<head><title>Down</title>"}}',
            "502: Down",
            id="in JSON",
        ),
        pytest.param(
            '520: \ufeff<?xml version="1.0"?>\n<!DOCTYPE html><html><head><title>Down</title>',
            "520: Down",
            id="XML",
        ),
        pytest.param("The key was refused (401).", "The key was refused (401).", id="no page"),
    ],
)
def test_a_page_in_a_reason_is_its_title(said: str, kept: str) -> None:
    assert without_page(said) == kept


@pytest.mark.parametrize(
    "said",
    [
        "a < b and <title>",
        "Unexpected token in response: expected JSON, got <html> tag. Check base URL.",
        "The tag <html lang='x'> is not allowed in this field (400 invalid_request)",
        "Error 400: <html> is not allowed in this field",
        '400 {"error":{"message":"The text <!DOCTYPE html><html> cannot be read."}}',
        "Use `<html><body>` here",
        'x.ts(3,1): error TS1005: "<html>" expected.\n<html>\n<head>',
        '400 {"error":{"message":"bad input: <html><body>x</body> is not allowed"}}',
        "index.html:120: <html><p>",
        """Unexpected token '<', "<!DOCTYPE html>" is not valid JSON""",
    ],
)
def test_a_reason_that_mentions_html_stays(said: str) -> None:
    assert without_page(said) == said


def test_a_long_reason_is_read_in_little_time() -> None:
    parts = ("<!doctype ", "<html ", "<!--", "<title", " ", "<!doctype html>", "<html>", "520:")
    began = time.monotonic()
    for part in parts:
        without_page(part * (400_000 // len(part)))
        without_page("<html><head>" + part * (400_000 // len(part)))
    assert time.monotonic() - began < 5


def test_a_title_past_what_the_sandbox_sends_is_named_as_a_page() -> None:
    page = _PAGE.replace("<title>", f"<style>{'a{}' * 1000}</style><title>")
    sent = cut_by_runner({"text": page}, text=500)["text"]
    assert without_page(sent) == "the model provider answered with a web page"


def test_a_secret_in_a_title_is_masked_before_the_cut() -> None:
    secret = "sk-" + "ab" * 12
    title = "x" * 490 + secret
    control = _Control()
    control.redactor = SecretRedactor({"KEY": secret})
    failure = cut_by_runner({"text": f"<html><head><title>{title}</title>{'.' * 900}"}, text=500)

    _relay([_event("error", failure), _FAILED], control=control)

    (text,) = [payload["text"] for kind, payload in control.events if kind == "error"]
    assert text.startswith("x" * 480) and "sk-" not in text


def test_the_other_reasons_name_the_page_too() -> None:
    control = _Control()
    compaction = {"phase": "compaction_aborted", "text": f"520 {_PAGE}"}
    _relay([_event("lifecycle", compaction), _FAILED], control=control)
    assert ("lifecycle", {**compaction, "text": f"520: {_TITLE}"}) in control.events

    broken = {"kind": "error", "detail": f"the agent said 520: {_PAGE}", "owner_readable": True}
    assert _relay([broken]).reported_failure == (f"sandbox failed: the agent said 520: {_TITLE}")
    assert grok_error(
        {"message": "Internal error", "data": f"API error (status 520): {_PAGE}"}
    ) == {
        "message": f"API error (status 520): {_TITLE}",
        "data": f"API error (status 520): {_PAGE}",
    }


def _event(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "event", "event_type": event_type, "payload": payload}


def test_a_failed_turn_and_its_retry_notice_show_the_title_of_the_page() -> None:
    control = _Control()
    retry = cut_by_runner({"phase": "api_retry", "attempt": 1, "message": _PAGE}, message=500)
    failure = cut_by_runner({"text": f"520 {_PAGE}"}, text=2000)

    outcome = _relay(
        [_event("lifecycle", retry), _event("error", failure), _FAILED], control=control
    )

    assert outcome.reported_failure == f"agent reported an error: 520: {_TITLE}"
    assert ("lifecycle", {"phase": "api_retry", "attempt": 1, "message": _TITLE}) in control.events
    assert ("error", {"text": f"520: {_TITLE}"}) in control.events


def test_what_a_command_or_an_answer_says_of_a_page_stays() -> None:
    control = _Control()
    spoken = _event("message", {"role": "assistant", "text": _PAGE})
    ended = {"kind": "result", "status": "completed", "exit_code": 0}

    _relay([spoken, ended], control=control)

    assert ("message", {"role": "assistant", "text": _PAGE}) in control.events
